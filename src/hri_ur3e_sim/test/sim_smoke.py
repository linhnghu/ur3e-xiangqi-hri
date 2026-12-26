"""Manual smoke test. Requires a fresh Gazebo world started with play:=false."""

import argparse
import os
from time import monotonic

import rclpy
from rclpy.node import Node

from hri_ur3e_sim.arm import SimArm
from hri_xiangqi.match import Match


def main():
    parser = argparse.ArgumentParser()
    faults = parser.add_mutually_exclusive_group()
    faults.add_argument('--inject-fault', action='store_true', help='Stop before the second capture transfer')
    faults.add_argument('--inject-timeout', action='store_true', help='Expire an accepted Gazebo goal')
    args = parser.parse_args()
    assert os.getenv('ROS_DOMAIN_ID') == '154' and os.getenv('ROS_LOCALHOST_ONLY') == '1'
    rclpy.init()
    node = Node('xiangqi_sim_check')
    arm = SimArm(node, 1.5)
    game = Match(arm, offline=True)

    def wait(callback, seconds=50, *, expect_fault=False):
        end = monotonic() + seconds
        while monotonic() < end:
            rclpy.spin_once(node, timeout_sec=0.01)
            game.tick()
            if game.failed and not expect_fault:
                raise RuntimeError(game.feedback)
            if callback():
                return
        raise TimeoutError(game.status)

    try:
        wait(lambda: game.ready, 25)
        if args.inject_timeout:
            original = arm._run_goal
            arm._run_goal = lambda goal, seconds: original(goal, 0)
            game.hear('B3 sang B10')
            wait(lambda: game.failed, expect_fault=True)
            assert 'Quá thời gian' in arm.error and not game.game.history
            assert not arm.ready(game.positions)
            wait(lambda: not arm.goal_pending, seconds=8, expect_fault=True)
            assert not game.game.history and not arm.scene['held']
            print('PASS · goal hết hạn đã kết thúc, không ghi nước đi.')
            return
        game.hear('Đố mình')
        game.hear('B8')
        game.hear('B10')
        assert game.solved == 1 and not game.game.history and arm.task is None
        game.hear('Đưa pháo vào giữa')
        assert game.dialogue.options and arm.task is None
        game.hear('Khoan đã')
        if args.inject_fault:
            start = arm.start

            def fail_before_capture(positions, step, *, park):
                if step.source == 'B3':
                    raise ValueError('Simulated failure before transfer 2')
                start(positions, step, park=park)

            arm.start = fail_before_capture
        game.hear('B3 sang B10')
        game.hear('Robot đang làm gì?')
        assert 'đang đi Pháo B3' in game.dialogue.lines[-1][1] and not game.game.history
        if args.inject_fault:
            wait(lambda: game.failed, expect_fault=True)
            arm.start = start
            assert game.can_recover and not game.synced and game.positions['B10'] == '@B10'
            game.hear('Hoàn tác')
            assert not game.pending and not game.game.history
            game.hear('Thử lại')
            assert game.pending and game.plan[0].source == 'B3'
            print('PASS · phục hồi sau bước 1, chỉ tiếp tục bước 2.')
        wait(lambda: game.ready and len(game.game.history) == 2)
        game.hear('Vừa rồi mình đi gì?')
        assert 'Pháo B3 ăn ở B10' in game.dialogue.lines[-1][1]
        assert game.positions['B10'] == '@B10' and game.provider == 'local'
        game.hear('Hoàn tác')
        wait(lambda: game.ready and not game.game.turns)
        assert all(t == cell for t, cell in game.positions.items())
        assert arm.ready(game.positions)
        print('PASS · câu đố, hủy, hỏi khi đang gắp, ăn quân, đi Đen và hoàn tác đủ 32 quân.')
    finally:
        game.close()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
