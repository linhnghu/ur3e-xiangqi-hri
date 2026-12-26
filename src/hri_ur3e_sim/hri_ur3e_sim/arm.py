"""Feedback-driven UR3e arm drivers (Gazebo simulation and ur_robot_driver hardware interface)."""

import json
import os
from abc import ABC, abstractmethod
from math import dist, isfinite
from time import monotonic
from uuid import uuid4

from .layout import (
    CLEAR,
    HEIGHT,
    JOINTS,
    PARK,
    SITES,
    SURFACE,
    TILES,
    TOUCH,
    Transfer,
    after,
    joints,
    trajectory_profile,
)

__all__ = ['ArmBackend', 'SimArm', 'Transfer', 'UrDriverArm', 'after', 'verified']


def verified(scene, positions):
    if (
        not scene
        or scene['held']
        or set(scene['pieces']) != TILES.keys()
        or positions.keys() != TILES.keys()
        or len(set(positions.values())) != 32
    ):
        return False
    for name, cell in positions.items():
        xyz = scene['pieces'][name]
        if not xyz[3] > 0.996 or not dist(xyz[:3], (*SITES[cell], SURFACE + HEIGHT / 2)) < 0.0016:
            return False
    return True


def _valid_scene(frame):
    def number(value):
        return type(value) in (int, float) and isfinite(value)

    def vector(value, size):
        return isinstance(value, list) and len(value) == size and all(map(number, value))

    return (
        isinstance(frame, dict)
        and number(frame.get('t'))
        and isinstance(frame.get('ack'), str)
        and isinstance(frame.get('held'), str)
        and (not frame['held'] or frame['held'] in TILES)
        and vector(frame.get('tip'), 3)
        and isinstance(frame.get('pieces'), dict)
        and frame['pieces'].keys() == TILES.keys()
        and all(vector(xyz, 4) for xyz in frame['pieces'].values())
    )


class ArmBackend(ABC):
    """Common non-blocking interface for simulated and physical UR3e arms."""

    error: str | None = None
    task = None
    stage: str = ''
    speed: float = 1.0
    goal_pending = False

    def _terminal(self, future):
        # A cancellation acknowledgement alone does not mean motion has stopped.
        if not future.cancelled() and not future.exception():
            if future.result().status in (4, 5, 6):
                self.goal_pending = False

    def _cancel_late(self, sent):
        if sent.cancelled() or sent.exception():
            return
        handle = sent.result()
        if not handle.accepted:
            self.goal_pending = False
            return
        try:
            handle.get_result_async().add_done_callback(self._terminal)
        finally:
            handle.cancel_goal_async()

    def _run_goal(self, goal, seconds):
        if self.goal_pending:
            raise ValueError('Chưa xác nhận quỹ đạo trước đã kết thúc.')
        sent = self.client.send_goal_async(goal)
        self.goal_pending = True
        try:
            yield from self.until(sent.done, 3, 'Không nhận được phản hồi quỹ đạo.')
        except (ValueError, GeneratorExit):
            sent.add_done_callback(self._cancel_late)
            raise
        handle = sent.result()
        if not handle.accepted:
            self.goal_pending = False
            raise ValueError('Bộ điều khiển từ chối quỹ đạo.')
        response = None
        try:
            response = handle.get_result_async()
            yield from self.until(response.done, seconds, 'Quá thời gian thực hiện quỹ đạo.')
            result = response.result()
            if result.status in (4, 5, 6):
                self.goal_pending = False
            if result.status != 4 or result.result.error_code:
                raise ValueError('UR3e dừng trước đích. ' + result.result.error_string)
        finally:
            if self.goal_pending:
                try:
                    handle.cancel_goal_async()
                finally:
                    if response is not None:
                        response.add_done_callback(self._terminal)

    def until(self, predicate, seconds, message):
        deadline = monotonic() + seconds
        while not predicate():
            if monotonic() >= deadline:
                raise ValueError(message)
            yield

    @abstractmethod
    def ready(self, positions) -> bool:
        """Return True when the arm and board state are verified and idle."""

    @abstractmethod
    def start(self, positions, step: Transfer, *, park: bool = False) -> None:
        """Begin executing a single validated piece transfer."""

    @abstractmethod
    def tick(self) -> bool | None:
        """Advance in-flight transfer; return None while running, True on success, False on fault."""

    def recover(self, positions) -> bool:
        """Attempt safe fault recovery when no piece is held and board matches positions."""
        return False


class SimArm(ArmBackend):
    """Gazebo Fortress driver using quintic blended trajectories and /joint_states feedback."""

    MAX_GRASP_ATTEMPTS = 2

    def __init__(self, node, speed):
        from control_msgs.action import FollowJointTrajectory
        from rclpy.action import ActionClient
        from sensor_msgs.msg import JointState
        from std_msgs.msg import String

        if os.environ.get('ROS_LOCALHOST_ONLY') != '1' or os.getenv('ROS_DISCOVERY_SERVER'):
            raise ValueError('Mô phỏng chỉ chạy trên localhost')
        self.node = node
        self.speed = speed
        self._fjt_type = FollowJointTrajectory
        self._str_type = String
        self.client = ActionClient(
            node, FollowJointTrajectory, '/joint_trajectory_controller/follow_joint_trajectory'
        )
        self.valve = node.create_publisher(String, '/xiangqi/suction', 5)
        self.scene = self.task = self.error = None
        self.actual_joints = None
        self.seen = 0.0
        self.stage = 'Chờ Gazebo'
        self.pose = PARK
        node.create_subscription(String, '/xiangqi/scene', self.observe, 1)
        node.create_subscription(JointState, '/joint_states', self.observe_joints, 1)

    def observe(self, msg):
        try:
            frame = json.loads(msg.data)
            if not _valid_scene(frame):
                return
        except (TypeError, ValueError, OverflowError, RecursionError):
            return
        if self.scene and frame['t'] < self.scene['t']:
            self.error = 'Đồng hồ mô phỏng đã đặt lại. Mở lại ván.'
        self.scene, self.seen = frame, monotonic()

    def observe_joints(self, msg):
        if not msg.name or len(msg.position) < len(msg.name):
            return
        table = dict(zip(msg.name, msg.position))
        if all(j in table for j in JOINTS):
            self.actual_joints = tuple(float(table[j]) for j in JOINTS)

    def recover(self, positions):
        if (
            self.goal_pending or self.task is not None
            or not self.scene
            or not self.client.server_is_ready()
            or not self.valve.get_subscription_count()
            or monotonic() - self.seen >= 1
            or self.scene.get('held')
            or not verified(self.scene, positions)
        ):
            return False
        tip = tuple(self.scene['tip'])
        if 0.220 <= tip[0] <= 0.436 and abs(tip[1]) <= 0.230 and TOUCH - 0.001 <= tip[2] <= CLEAR + 0.002:
            self.pose = tip
            self.error = None
            self.stage = ''
            return True
        return False

    def ready(self, positions):
        return (
            not self.goal_pending and not self.error
            and self.task is None
            and self.client.server_is_ready()
            and self.valve.get_subscription_count()
            and monotonic() - self.seen < 1
            and verified(self.scene, positions)
            and dist(self.pose, self.scene['tip']) < 0.0015
        )

    def start(self, positions, step, *, park=False):
        if not self.ready(positions):
            raise ValueError('Chưa xác nhận được bàn và đầu hút.')
        expected = after(positions, step)
        self.task = self.transfer(step, expected, park)
        self.started = monotonic()
        self.node.get_logger().info(f'UR3e · {step.source} → {step.target}')

    def tick(self):
        if self.task is None:
            return None
        try:
            if self.error or monotonic() - self.seen > 2:
                self.task.close()
                raise ValueError(self.error or 'Mất dữ liệu Gazebo')
            next(self.task)
        except StopIteration:
            self.task = None
            self.stage = ''
            self.node.get_logger().info(f'Hoàn tất · {monotonic() - self.started:.2f} s')
            return True
        except Exception as ex:  # noqa: BLE001 - fail closed for ROS and plugin faults
            self.error = str(ex) or 'Lỗi điều khiển mô phỏng'
            self.task = None
            self.node.get_logger().error(self.error)
            return False

    def go(self, *path):
        from rclpy.duration import Duration
        from trajectory_msgs.msg import JointTrajectoryPoint

        if not path:
            return
        goal = self._fjt_type.Goal()
        goal.trajectory.joint_names = JOINTS
        profile = trajectory_profile(
            [self.pose, *path], self.speed, start_joints=self.actual_joints
        )
        lead = 0.025
        for q, vel, acc, t in profile[1:]:
            goal.trajectory.points.append(
                JointTrajectoryPoint(
                    positions=list(q),
                    velocities=list(vel),
                    accelerations=list(acc),
                    time_from_start=Duration(seconds=lead + t).to_msg(),
                )
            )
        end = path[-1]
        if not goal.trajectory.points:
            self.pose = end
            return
        yield from self._run_goal(goal, (lead + profile[-1][3]) * 4 + 3)
        yield from self.until(
            lambda: dist(self.scene['tip'], end) < 0.0006, 1.5, 'Đầu hút chưa tới đích.'
        )
        self.pose = end

    def grip(self, name):
        token = uuid4().hex
        self.valve.publish(self._str_type(data=token + ' ' + name))
        yield from self.until(
            lambda: self.scene['ack'].startswith(token + ' '), 2, 'Van hút mất phản hồi.'
        )
        if self.scene['ack'] != token + ' ok' or self.scene['held'] != ('' if name == 'off' else name):
            raise ValueError('Đầu hút chưa tiếp xúc đúng quân.')

    def transfer(self, step, expected, park):
        a, b = SITES[step.source], SITES[step.target]
        self.stage = 'Lấy ' + step.source
        for attempt in range(1, self.MAX_GRASP_ATTEMPTS + 1):
            yield from self.go((*a, CLEAR), (*a, TOUCH))
            try:
                yield from self.grip(step.tile)
                break
            except ValueError:
                if attempt >= self.MAX_GRASP_ATTEMPTS or self.scene.get('held'):
                    raise
                self.node.get_logger().warning(f'Thử hút lại {step.source} (lần {attempt + 1})')
                yield from self.go((*a, CLEAR))
        self.stage = 'Đặt ' + step.target
        yield from self.go((*a, CLEAR), (*b, CLEAR), (*b, TOUCH + 0.0006))
        yield from self.grip('off')
        self.stage = 'Kiểm tra bàn'
        path = [(*b, CLEAR)]
        if park:
            path.append(PARK)
        yield from self.go(*path)
        # Require three distinct settled measurements, including every bystander.
        for _ in range(3):
            last = self.scene['t']
            yield from self.until(
                lambda t=last: self.scene['t'] > t and verified(self.scene, expected),
                1.6,
                'Vị trí quân chưa khớp sau khi thả. Dừng ván để kiểm tra.',
            )


class UrDriverArm(ArmBackend):
    """Hardware adapter template for physical UR3e via ur_robot_driver + digital IO suction.

    Uses calibrated DH parameters, /scaled_joint_trajectory_controller, /io_and_status_controller/set_io,
    and camera-based BoardVision verification instead of Gazebo ground-truth /xiangqi/scene.
    """

    def __init__(
        self,
        node,
        vision,
        *,
        speed=0.75,
        dh=None,
        controller_topic='/scaled_joint_trajectory_controller/follow_joint_trajectory',
        io_service='/io_and_status_controller/set_io',
        suction_pin=0,
        recovery_check=None,
    ):
        from control_msgs.action import FollowJointTrajectory
        from rclpy.action import ActionClient
        from sensor_msgs.msg import JointState

        self.node = node
        self.vision = vision
        self.speed = min(1.0, max(0.5, float(speed)))
        self.dh = dh
        self.suction_pin = int(suction_pin)
        self._fjt_type = FollowJointTrajectory
        self.client = ActionClient(node, FollowJointTrajectory, controller_topic)
        self.io_service_name = io_service
        self.io_client = None
        self.recovery_check = recovery_check
        self.joints_seen = None
        self.actual_joints = None
        self.pose = PARK
        self.task = self.error = None
        self.stage = 'Chờ UR3e thật'
        node.create_subscription(JointState, '/joint_states', self._on_joints, 1)

    def _on_joints(self, msg):
        table = dict(zip(msg.name, msg.position))
        if all(j in table for j in JOINTS):
            self.actual_joints = tuple(float(table[j]) for j in JOINTS)
            self.joints_seen = monotonic()

    def recover(self, positions):
        """Require an independent idle, suction-off and board/rack check at PARK.

        The overhead camera only knows colours. The hardware integrator must
        supply recovery_check(positions) to confirm the remaining conditions.
        Recovery itself never sends trajectories, valve or unlock commands.
        """
        now = monotonic()
        seen = getattr(self.vision, 'seen', None)
        if (
            self.goal_pending or self.task is not None or not self.error or self.recovery_check is None
            or self.joints_seen is None or not 0 <= now - self.joints_seen < 1
            or self.actual_joints is None or seen is None or not 0 <= now - seen < 1.5
        ):
            return False
        try:
            if (
                not self.client.server_is_ready()
                or not self.vision.matches_board(positions)
                or not dist(self.actual_joints, joints(*PARK, dh=self.dh)) < 0.01
                or self.recovery_check(positions.copy()) is not True
            ):
                return False
        except (OSError, RuntimeError, ValueError) as ex:
            self.node.get_logger().error(f'Chưa xác nhận được trạng thái UR3e: {ex}')
            return False
        self.pose = PARK
        self.error = None
        self.stage = ''
        return True

    def ready(self, positions):
        return (
            not self.goal_pending and not self.error
            and self.task is None
            and self.actual_joints is not None
            and self.client.server_is_ready()
            and self.vision is not None
            and self.vision.matches_board(positions)
        )

    def start(self, positions, step, *, park=False):
        if not self.ready(positions):
            raise ValueError('Chưa xác nhận được UR3e thật và camera bàn cờ.')
        expected = after(positions, step)
        self.task = self._execute(step, expected, park)

    def _execute(self, step, expected, park):
        # Kept conservative and explicit: real-hardware deployments require ur_msgs/srv/SetIO.
        try:
            from ur_msgs.srv import SetIO
        except ImportError as ex:
            raise ValueError('Cần cài ros-humble-ur-msgs và ur_robot_driver cho UR3e thật.') from ex
        if self.io_client is None:
            self.io_client = self.node.create_client(SetIO, self.io_service_name)
        io_client = self.io_client
        if not io_client.service_is_ready():
            raise ValueError('Chưa kết nối được dịch vụ IO van hút trên UR3e.')
        a, b = SITES[step.source], SITES[step.target]
        self.stage = 'Lấy ' + step.source
        yield from self._move((*a, CLEAR), (*a, TOUCH))
        yield from self._set_suction(io_client, SetIO, True)
        self.stage = 'Đặt ' + step.target
        yield from self._move((*a, CLEAR), (*b, CLEAR), (*b, TOUCH + 0.001))
        yield from self._set_suction(io_client, SetIO, False)
        self.stage = 'Kiểm tra camera'
        path = [(*b, CLEAR), PARK] if park else [(*b, CLEAR)]
        yield from self._move(*path)
        deadline = monotonic() + 2.5
        while not self.vision.matches_board(expected):
            if monotonic() >= deadline:
                raise ValueError('Camera chưa xác nhận vị trí quân sau khi thả.')
            yield

    def _set_suction(self, io_client, srv_type, enabled):
        req = srv_type.Request()
        req.fun = 1  # FUN_SET_DIGITAL_OUT
        req.pin = self.suction_pin
        req.state = 1.0 if enabled else 0.0
        call = io_client.call_async(req)
        deadline = monotonic() + 2.0
        while not call.done():
            if monotonic() >= deadline:
                raise ValueError('Quá hạn điều khiển van hút UR3e.')
            yield
        if not call.result().success:
            raise ValueError('Bộ điều khiển UR3e từ chối lệnh van hút.')
        settle = monotonic() + 0.18
        while monotonic() < settle:
            yield

    def _move(self, *path):
        if not path:
            return
        from rclpy.duration import Duration
        from trajectory_msgs.msg import JointTrajectoryPoint

        goal = self._fjt_type.Goal()
        goal.trajectory.joint_names = JOINTS
        profile = trajectory_profile(
            [self.pose, *path], self.speed, start_joints=self.actual_joints, dh=self.dh
        )
        lead = 0.04
        for q, vel, acc, t in profile[1:]:
            goal.trajectory.points.append(
                JointTrajectoryPoint(
                    positions=list(q),
                    velocities=list(vel),
                    accelerations=list(acc),
                    time_from_start=Duration(seconds=lead + t).to_msg(),
                )
            )
        if not goal.trajectory.points:
            return
        yield from self._run_goal(goal, (lead + profile[-1][3]) * 4 + 3)
        self.pose = path[-1]

    def tick(self):
        if self.task is None:
            return None
        try:
            next(self.task)
        except StopIteration:
            self.task = None
            self.stage = ''
            return True
        except Exception as ex:  # noqa: BLE001
            self.error = str(ex) or 'Lỗi điều khiển UR3e'
            self.task = None
            return False
