"""Exercise both trajectory backends with in-memory ROS action futures."""

from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from hri_ur3e_sim.arm import SimArm, UrDriverArm
from hri_ur3e_sim.layout import PARK, CLEAR, SITES
from hri_ur3e_sim.vision import BoardVision, VisionSnapshot
from hri_xiangqi.game import Game


@pytest.fixture(params=[SimArm, UrDriverArm])
def arm(request):
    from control_msgs.action import FollowJointTrajectory

    arm = request.param.__new__(request.param)
    arm.client = Mock()
    arm.vision = Mock()
    arm._fjt_type = FollowJointTrajectory
    arm.node = Mock()
    arm.pose, arm.actual_joints, arm.dh = PARK, None, None
    return arm


def motion(arm, dst):
    return (arm.go if isinstance(arm, SimArm) else arm._move)(dst)


@pytest.mark.parametrize("late", [True, False])
def test_cancel_goal_on_timeout(arm, monkeypatch, late):
    now = [0.0]
    monkeypatch.setattr("hri_ur3e_sim.arm.monotonic", lambda: now[0])
    sent, result = Future(), Future()
    handle = Mock(accepted=True)
    handle.get_result_async.return_value = result
    arm.client.send_goal_async.return_value = sent
    if not late:
        sent.set_result(handle)
    gen = motion(arm, (*SITES["H3"], CLEAR))
    next(gen)
    now[0] = 100
    with pytest.raises(ValueError):
        next(gen)
    if late:
        sent.set_result(handle)
    handle.cancel_goal_async.assert_called_once()
    assert arm.goal_pending and not arm.ready(Game().positions)
    assert not arm.recover(Game().positions)
    result.set_result(SimpleNamespace(status=5))
    assert not arm.goal_pending and arm.pose == PARK


def test_stationary(arm):
    assert list(motion(arm, PARK)) == []
    arm.client.send_goal_async.assert_not_called()


def test_frozen_frame(monkeypatch):
    positions = Game().positions
    v = BoardVision()
    v.latest = VisionSnapshot(v.expected_colors(positions), False, 16, 16)
    v.seen = 10
    for now, valid in [(10.1, True), (11.5, False), (610, False), (9, False)]:
        monkeypatch.setattr("hri_ur3e_sim.vision.monotonic", lambda now=now: now)
        assert v.matches_board(positions) is valid


@pytest.mark.parametrize(
    "data", ["bad", "null", "[]", "{}", '{"t":NaN}', '{"t":1,"pieces":{}}']
)
def test_bad_scene(data):
    arm = SimArm.__new__(SimArm)
    arm.scene, arm.seen = None, 3
    arm.observe(SimpleNamespace(data=data))
    assert arm.scene is None and arm.seen == 3
