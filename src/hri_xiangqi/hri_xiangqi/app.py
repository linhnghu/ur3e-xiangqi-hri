"""Single-host ROS 2 process for Xiangqi, Gemini Live and the simulated arm."""

import argparse
import json
import os
from pathlib import Path
from time import monotonic, sleep

from .adaptation import MAX_ELO, MIN_ELO
from .game import close_engine
from .match import Match
from .view import View


def _connect_camera_vision(node, match):
    """Subscribe to overhead /xiangqi/camera at <= 1.5 Hz and publish /xiangqi/vision."""
    import numpy as np
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from sensor_msgs.msg import Image
    from std_msgs.msg import String

    from hri_ur3e_sim.vision import BoardVision

    vision = BoardVision()
    pub = node.create_publisher(String, '/xiangqi/vision', 1)
    state = {'last': 0.0}

    def on_image(msg):
        now = monotonic()
        if now - state['last'] < 0.7 or msg.encoding not in ('rgb8', 'bgr8'):
            return
        state['last'] = now
        try:
            arr = np.frombuffer(msg.data, dtype=np.uint8).reshape((msg.height, msg.width, 3))
            if msg.encoding == 'bgr8':
                arr = arr[:, :, ::-1]
            snap = vision.analyze_rgb(arr)
            pub.publish(
                String(
                    data=json.dumps(
                        {
                            'occluded': snap.occluded,
                            'red_count': snap.red_count,
                            'black_count': snap.black_count,
                            'matches_game': vision.matches_board(match.positions),
                        }
                    )
                )
            )
        except ValueError:
            return

    node.create_subscription(
        Image,
        '/xiangqi/camera',
        on_image,
        QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT),
    )
    return vision


def main():
    parser = argparse.ArgumentParser(description='Cờ tướng cùng Mây')
    parser.add_argument('--sim', action='store_true')
    parser.add_argument('--debug', action='store_true', default=os.getenv('XQ_DEBUG') == 'true')
    parser.add_argument('--elo', default=os.getenv('XQ_ELO', 'auto'))
    args = parser.parse_args()
    if args.elo != 'auto':
        if not args.elo.isdecimal() or not MIN_ELO <= int(args.elo) <= MAX_ELO:
            parser.error('Elo cần là auto hoặc số nguyên từ 600 đến 2600.')
        args.elo = int(args.elo)

    rclpy = None
    node = None
    shutdown_exc = (KeyboardInterrupt,)
    try:
        import rclpy as _rclpy
        from rclpy.executors import ExternalShutdownException
        from rclpy.node import Node
        from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
        from std_msgs.msg import String

        rclpy = _rclpy
        shutdown_exc = (KeyboardInterrupt, ExternalShutdownException)
    except ImportError:
        if args.sim:
            raise

    if rclpy is not None:
        rclpy.init(args=[])
        node = Node('co_tuong')
        pub = node.create_publisher(
            String,
            '/xiangqi/state',
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL),
        )

        def publish(data):
            pub.publish(String(data=json.dumps(data, ensure_ascii=False)))

    else:

        def publish(_data):
            return None

    runtime = os.getenv('XQ_RUNTIME')
    profile_path = Path(runtime) / 'profile.json' if runtime else None
    arm = visual = None
    view = game = None
    try:
        if args.sim:
            from hri_ur3e_sim.arm import SimArm
            from hri_ur3e_sim.visual import Visual

            arm = SimArm(node, float(os.getenv('XQ_SPEED', '1.25')))
            visual = Visual(node)
        game = Match(
            arm,
            offline=os.getenv('XQ_OFFLINE') == 'true',
            audio=os.getenv('XQ_AUDIO') == 'true',
            publish=publish,
            level=args.elo,
            debug=args.debug,
            profile_path=profile_path,
        )
        if node is not None:
            node.create_subscription(
                String,
                '/xiangqi/expression',
                lambda msg: game.mood.add(msg.data, monotonic()),
                QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT),
            )

            def _on_expression_detail(msg):
                try:
                    game.mood.add_visual_detail(json.loads(msg.data), monotonic())
                except ValueError:
                    return

            node.create_subscription(
                String,
                '/xiangqi/expression_detail',
                _on_expression_detail,
                QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT),
            )
            if args.sim:
                _connect_camera_vision(node, game)
        view = View(game)
        debug = None
        if args.debug:
            from .debug import DebugView

            debug = DebugView(view.window, game)
            print('[Debug] Đang theo dõi Elo và cảm xúc trong ván.', flush=True)
        if not game.offline:
            game.live.start()
        while (rclpy is None or rclpy.ok()) and not view.closed:
            t0 = monotonic()
            if rclpy is not None:
                rclpy.spin_once(node, timeout_sec=0.006)
                for _ in range(7):
                    if monotonic() - t0 >= 0.008:
                        break
                    rclpy.spin_once(node, timeout_sec=0.0)
            game.tick()
            if visual:
                visual.update(arm.scene)
            view.update()
            if debug and not view.closed:
                debug.update()
            elapsed = monotonic() - t0
            if elapsed < 0.008:
                sleep(0.008 - elapsed)
        if rclpy is not None and rclpy.ok() and arm and arm.task:
            game.live.stop()
            node.get_logger().info('Chờ UR3e thả quân trước khi đóng mô phỏng.')
            while rclpy.ok() and arm.tick() is None:
                rclpy.spin_once(node, timeout_sec=0.01)
                visual.update(arm.scene)
    except shutdown_exc:
        pass
    finally:
        if game:
            game.close()
        close_engine()
        if view:
            view.window.destroy()
        if node is not None:
            node.destroy_node()
        if rclpy is not None:
            rclpy.try_shutdown()


if __name__ == '__main__':
    main()
