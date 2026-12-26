"""End-to-end regressions for local Xiangqi dialogue, timing and arm faults."""

from concurrent.futures import Future
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from hri_ur3e_sim.arm import UrDriverArm
from hri_ur3e_sim.layout import JOINTS, PARK, after, joints
from hri_xiangqi.adaptation import MoodWindow, adapt, speech_sentiment_details
from hri_xiangqi.game import Game
from hri_xiangqi.match import Match
from hri_xiangqi.speech import choose_source, classify, coordinates, repeats_playback


@pytest.fixture
def match():
    m = Match(offline=True, audio=True)
    m.pool.submit = Mock(side_effect=lambda *_: Future())
    yield m
    m.close()


@pytest.mark.parametrize(
    ("text", "action"),
    [
        ("xin thua", "surrender"),
        ("xin hàng", "surrender"),
        ("xin thua ván này", "surrender"),
        ("xin thua và chơi ván mới nhé", "surrender_reset"),
        ("Chờ mình tí", "pause"),
        ("Chờ tôi một chút", "pause"),
        ("Mình bận rồi", "pause"),
        ("Cho mình đi lại được không?", "undo"),
        ("Mình đi nhầm rồi", "undo"),
        ("Mình bí quá", "hint"),
        ("Đừng đi pháo 2 bình 5", "chat"),
        ("Nếu mình xin thua thì sao?", "chat"),
        ("Chắc mình thua mất rồi", "chat"),
        ("Dùng pháo 2 bình 5 có tốt không?", "chat"),
    ],
)
def test_intent_before_stripping(text, action):
    assert classify(text, Game(), spoken=True)[0] == action


@pytest.mark.parametrize(
    ("text", "move"),
    [
        ("ừ cho mình dùng pháo 2 ăn mã H10 đi", "H3H10"),
        ("à cho mình đi B1 sang C3 đi", "B1C3"),
        ("rồi đi mã 2 tiến 3 nhé", "H1G3"),
        ("Dùng pháo 2 bình 5", "H3E3"),
        ("Lấy mã 8 tiến 7", "B1C3"),
        ("Lấy mã ở B10", "B3B10"),
        ("Dùng con pháo 2 ăn mã", "H3H10"),
        ("Dùng tốt E4 tiến 1", "E4E5"),
        ("Dùng H3 sang E3", "H3E3"),
    ],
)
def test_conversational_moves(text, move):
    assert classify(text, Game(), spoken=True) == ("move", move)


def test_files_and_spoken_cells():
    g = Game()
    for move in ("I1I2", "H8D8", "I2H2", "D8H8"):
        g.commit(g.plan(move))
    assert classify("Xe 1 sang I3", g) == ("clarify", None)
    assert coordinates("xe từ đâu") == []
    assert coordinates("Cê bốn sang xê năm") == ["C4", "C5"]
    g = Game()
    for move in ("H3H5", "A7A6", "B3H3", "I7I6"):
        g.commit(g.plan(move))
    assert classify("Sau pháo bình 5", g) == ("move", "H3E3")


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Pháo B3 ăn B8", "ngòi"),
        ("Mã B1 sang D2", "cản chân"),
        ("Tốt E4 sang D4", "qua sông"),
        ("Xe A1 sang A5", "A4"),
    ],
)
def test_illegal_named_move(match, text, reason):
    match.hear(text)
    assert reason in match.dialogue.lines[-1][1] and not match.game.history


def test_short_moves_and_unique_target(match):
    assert choose_source(("B3B10", "H3H10"), "b10") == ("move", "B3B10")
    assert classify("lên mã phải", match.game) == ("which", ("H1G3", "H1I3"))
    assert speech_sentiment_details("ăn tốt") is None
    match.hear("ăn tốt")
    assert not match.game.history and not match.mood.speech_samples
    for move in ("H3E3", "H8D8"):
        match.game.commit(match.game.plan(move))
    match.positions = match.game.positions.copy()
    match.hear("ăn tốt")
    assert match.game.history[-1] == "e3e7"


def test_recall_and_reference(match):
    match.live.remember("H3 sang E3 có tốt không?", "Dùng Tốt E4 làm ngòi nhắm Tốt E7.")
    assert match.reference() == "H3E3"
    assert "Pháo" in match.interpret("Vì sao đi vậy?")[2]
    match.live.remember("Ăn Mã thế nào?", "Pháo H3 nhảy qua ngòi H8 ăn Mã H10")
    assert match.reference() == "H3H10"
    match.live.remember("H3 sang E3?", "Hay đi B3 sang E3.")
    assert match.reference() is None
    for move in ("A1A3", "H8D8"):
        match.game.commit(match.game.plan(move))
    match.positions = match.game.positions.copy()
    assert "A3" in match.interpret("Quân đỏ vừa đi nước nào?")[2]
    assert "D8" in match.interpret("Quân đen vừa đi nước nào?")[2]
    assert not match.live.asks_last_move("Quân đỏ vừa đi nước nào?")


@pytest.mark.parametrize(
    "reset", ["Ván mới", "Dọn bàn chơi ván mới đi", "Xếp lại bàn chơi ván mới"]
)
def test_quiz_reset_and_surrender_ack(match, reset):
    match.hear("Đố mình")
    match.hear(reset)
    assert not match.quiz and not match.game.history
    match.hear("xin thua và chơi ván mới nhé")
    assert match.score["black"] == 1 and not match.game.result
    assert match.dialogue.lines[-1][0] == "Mây"


def test_solved_move_is_only_played_on_request(match):
    match.hear("Đố mình")
    match.hear("B10")
    assert match.reference() == "B3B10" and not match.game.turns
    match.hear("Đánh nước đó cho tôi")
    assert match.game.history == ["b3b10"]


@pytest.mark.parametrize("resume", ["Chơi tiếp", "Quay lại ván cờ"])
def test_pause_survives_opponent_move(match, resume):
    match.game.commit(match.game.plan("A1A3"))
    match.positions = match.game.positions.copy()
    assert "lượt bạn" not in match.interpret("Tiếp tục")[2]
    match.live.event("input", "Chờ mình tí")
    match.play("H8D8", opponent=True)
    match.live.event("end")
    assert match.paused
    match.hear(resume)
    assert not match.paused


def test_pause_while_thinking(match):
    match.play("A1A3")
    match.hear("Đợi mình chút")
    match.review.cancel()
    match.review = None
    match.play("H8D8", opponent=True)
    match.tick()
    assert match.paused and match.started is None


@pytest.mark.parametrize("change", ["time", "sequence", "board"])
def test_stale_hint(match, change):
    match.live.event("input", "Gợi ý")
    if change == "time":
        match.live.started -= 21
    elif change == "sequence":
        match.dialogue.sequence += 1
    else:
        match.epoch += 1
    match.live.event("end")
    assert match.analysis is None and "Lượt đã thay đổi" in match.dialogue.lines[-1][1]


def test_echo_and_nudge_backoff(match):
    assert repeats_playback("Đố mình", "Nói “Đố mình” để khởi động.")
    assert repeats_playback("Ván mới", "Bạn muốn chơi ván mới không?")
    assert not repeats_playback("bên phải", "bên trái hay bên phải?")
    match.started = match.last_conversation = monotonic() - 120
    match.absent_since = monotonic() - 60
    match.tick()
    assert not match.offered and not match.partner.note
    match.absent_since = None
    match.tick()
    assert match.offered and match.partner.note
    match.touch_activity()
    assert not match.offered and not match.partner.note
    for text in ("Thôi không cần đâu", "Không cần đâu nhé"):
        match.dialogue.invitation = match.command_version(), monotonic(), "hint"
        match.hear(text)
    assert match.nudge_declines == 2


@pytest.mark.parametrize("mode", ["pause", "quiz"])
def test_afk_return_preserves_clock(match, mode):
    match.hear("Chờ mình tí" if mode == "pause" else "Đố mình")
    now = monotonic()
    match.absent_since = now - 60
    match.pause_started = now - 50 if match.paused else None
    for i in range(12):
        match.mood.add("vui", now - (11 - i) * 0.5)
    match.tick()
    if mode == "pause":
        match.hear("Tiếp tục")
        assert match._effective_thinking(monotonic() + 10) == pytest.approx(10, abs=0.1)
    else:
        assert match.started is None and match.quiz


@pytest.mark.parametrize(
    ("text", "state"),
    [
        ("Mình hơi bối rối", "confused"),
        ("Mình lo lắng", "anxious"),
        ("Mình ngạc nhiên", "surprised"),
        ("Mình phấn khích", "excited"),
    ],
)
def test_explicit_mood(match, text, state):
    match.hear(text)
    assert match.observe()["affect_state"] == state


def test_negation_and_diacritics():
    assert speech_sentiment_details("Không hề tuyệt vời")["score"] < 50
    assert speech_sentiment_details("Đừng lo, không khó quá đâu")["score"] >= 50
    assert speech_sentiment_details("Không có gì kịch tính")["score"] < 50
    assert speech_sentiment_details("Buồn tẻ quá")["tag"] == "chan"


def test_camera_warmup_recency_and_detail_validation():
    w = MoodWindow()
    for bad in (None, float("nan"), "x", {}, 10**400):
        w.add_visual_detail({"label": "vui", "confidence": bad}, 1)
    assert not w.samples and not w.visual_details
    for i in range(3):
        w.add("met_moi", i * 0.55)
    assert (
        adapt(w.observe(1.1, 5, baseline_think=5), None, "auto")["emotion_delta"] == 0
    )
    for i in range(25):
        w.add("lo_lang" if i < 3 else "vui", 5 + i * 0.5)
    w.add_speech(25, -63, "met")
    obs = w.observe(17, 5, eval_swing=250)
    assert (
        obs["affect_state"] == "flow" and adapt(obs, None, "auto")["emotion_delta"] > 0
    )
    for i in range(151):
        w.add_visual_detail({"label": "buon", "valence": -0.8}, 20 + i / 10)
    assert len(w.visual_details) == len(w.samples) == 31
    for i in range(11):
        w.add_visual_detail(
            {"label": "vui", "valence": 0.84, "arousal": 0.85}, 38 + i * 0.5
        )
    assert len(w.visual_details) == len(w.samples) == 11
    obs = w.observe(43, 5, eval_swing=250)
    assert obs["emotion_score"] > 80 and obs["affect_state"] == "excited"


def test_arousal_does_not_imply_positive_sentiment():
    w = MoodWindow()
    w.add_prosody(94, 10, "hao_hung", arousal=1)
    obs = w.observe(10, 4)
    assert obs["arousal"] > 0 and obs["valence"] == 0
    assert adapt(obs, None, "auto")["emotion_delta"] == 0
    obs = w.observe(10, 4, eval_swing=-280)
    assert obs["affect_state"] == "frustrated"
    assert (
        adapt(
            {**obs, "emotion_score": 57, "expression_hint": "binh_thuong"}, None, "auto"
        )["emotion_delta"]
        < 0
    )
    for i in range(16):
        w.add("vui", 3 + i * 0.5)
    w.add_speech(14, 10, "cang_thang", confidence=0.90)
    conflict = w.observe(11, 10, eval_swing=-280)
    assert (
        conflict["affect_state"] == "frustrated"
        and conflict["expression_hint"] != "vui"
    )
    assert adapt(conflict, None, "auto")["opponent_elo"] < 1200


class FaultArm:
    def __init__(self, positions, fail_at, released=False):
        self.physical = positions.copy()
        self.fail_at = fail_at
        self.released = released
        self.starts = []
        self.task = self.error = None

    def ready(self, positions):
        return self.task is None and not self.error and self.physical == positions

    def start(self, positions, step, *, park):
        assert self.ready(positions)
        self.task = step
        self.starts.append(step.source)

    def tick(self):
        step, self.task = self.task, None
        failed = len(self.starts) == self.fail_at
        if not failed or self.released:
            self.physical = after(self.physical, step)
        if failed:
            self.error = "timeout"
        return not failed

    def recover(self, positions):
        if self.physical != positions:
            return False
        self.error = None
        return True


@pytest.mark.parametrize("released", [False, True])
def test_capture_fault_no_replay_or_early_commit(match, released):
    arm = match.arm = FaultArm(match.positions, 2, released)
    match.hear("B3B10")
    match.tick()
    match.tick()
    assert match.failed and not match.game.history and not match.synced
    match.hear("Hoàn tác")
    match.hear("B3B10")
    assert arm.starts == ["B10", "B3"]
    saved = arm.physical.copy()
    arm.physical["B3"] = "A2"
    match.hear("Thử lại")
    assert match.failed and not match.game.history and not match.pending
    arm.physical = saved
    match.hear("Thử lại")
    match.tick()
    assert arm.starts == (["B10", "B3"] if released else ["B10", "B3", "B3"])
    assert match.game.history == ["b3b10"]
    assert match.game.positions == match.positions == arm.physical


def test_failed_red_move_restores_choice_without_resubmission(match):
    arm = match.arm = FaultArm(match.positions, 1)
    match.hear("H3E3")
    match.tick()
    match.hear("Thử lại")
    assert match.ready and arm.starts == ["H3"] and not match.game.history


def test_black_retry_finishes_only_the_selected_move(match):
    match.game.commit(match.game.plan("H3E3"))
    match.positions = match.game.positions.copy()
    arm = match.arm = FaultArm(match.positions, 1)
    match.play("H8D8", opponent=True)
    match.tick()
    assert match.can_recover and not match.game.red
    match.hear("Thử lại")
    match.tick()
    assert match.game.history == ["h3e3", "h8d8"] and match.ready
    assert match.positions == match.game.positions == arm.physical
    match.pool.submit.assert_not_called()


def test_cancel_after_capture_and_confirm_next_reference(match):
    for move in ("H3E3", "H8D8", "E3E7", "D8D3"):
        match.game.commit(match.game.plan(move))
    match.positions = match.game.positions.copy()
    history = match.game.history.copy()
    match.live.remember("Xe A1 sang A2 có tốt không?")
    match.hear("Khoan đã, đừng đi nước đó")
    match.hear("Đánh nước đó")
    assert match.game.history == history and not match.reference()
    match.live.remember("Xe A1 sang A2 có tốt không?")
    match.hear("Đánh nước đó")
    assert match.game.history == history + ["a1a2"]


def test_voice_surrender_only_credits_winner_after_commit(match):
    match.live.event("input", "Xin thua")
    preview = match.live.board()
    assert "mình nhận ván thắng" in preview["say_exactly"]
    assert not match.game.result and not preview.get("winner")
    match.live.event("end")
    assert match.live.board()["winner"] == "Mây (Đen) thắng"


def test_hardware_recovery_needs_independent_confirmation_and_reuses_io():
    node, vision = Mock(), Mock()
    with patch("rclpy.action.ActionClient") as client:
        arm = UrDriverArm(node, vision)
        arm.error = "fault"
        arm._on_joints(SimpleNamespace(name=JOINTS, position=joints(*PARK)))
        positions = Game().positions
        assert not arm.recover(positions)
        arm.recovery_check = lambda _: True
        vision.seen = monotonic() - 5
        assert not arm.recover(positions)
        vision.seen = monotonic()
        vision.matches_board.return_value = False
        assert not arm.recover(positions)
        vision.matches_board.return_value = True
        assert arm.recover(positions) and not arm.error
        client.return_value.send_goal_async.assert_not_called()
        node.create_client.return_value.service_is_ready.return_value = False
        with patch.dict("sys.modules", {"ur_msgs.srv": SimpleNamespace(SetIO=Mock())}):
            for _ in range(2):
                with pytest.raises(ValueError, match="dịch vụ IO"):
                    next(arm._execute(None, positions, False))
        node.create_client.assert_called_once()
