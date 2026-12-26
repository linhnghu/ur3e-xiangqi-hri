"""Round 2 regressions with local boards and synthetic signals."""

from concurrent.futures import Future
from time import monotonic
from unittest.mock import Mock

import pytest

from hri_xiangqi.coach import Puzzle, explain_illegal, story_summary
from hri_xiangqi.dialogue import introduction
from hri_xiangqi.game import Game, evaluate
from hri_xiangqi.match import Match, Note
from hri_xiangqi.speech import _mentioned_moves, classify, discussed
from hri_xiangqi.view import View


@pytest.fixture
def match():
    m = Match(offline=True)
    yield m
    m.close()


@pytest.mark.parametrize(
    "line",
    [
        "H3, E3 ô nào tốt hơn?",
        "Pháo H3 với Pháo B3 con nào mạnh hơn?",
        "Mã B10 với Mã H10 bên nào nguy hiểm hơn?",
    ],
)
def test_compare(match, line):
    assert "HỢP LỆ" not in discussed(match.game, line)
    match.live.remember(line)
    assert not match.reference()


def test_passive_capture():
    fact = discussed(Game(), "Con mã ở H10 có bị pháo H3 ăn không?")
    assert not _mentioned_moves(Game(), "So sánh H3 với H8 và H10")
    assert "H3H10" in fact and "H10H3" not in fact


def test_connecting_deadline(match, monkeypatch):
    live = match.live
    monkeypatch.setattr(live, "process", object())
    monkeypatch.setattr("hri_live_voice.live_session.monotonic", lambda: 10)
    future = live.choose(["H8E8"], 5)
    assert live.selection.deadline == 15
    monkeypatch.setattr("hri_live_voice.live_session.monotonic", lambda: 15)
    live.poll_selection()
    assert future.done() and isinstance(future.exception(), ValueError)
    live.process = None


def test_retry_red_and_aiza(match, monkeypatch):
    match.hear("Aiza, nước này khó quá!")
    assert not match.feedback
    match.offline = False
    calls = []
    monkeypatch.setattr(match.live, "start", lambda: calls.append(1))
    match.hear("Thử lại")
    assert calls == [1] and not match.game.history


def position(line):
    game = Game()
    for move in line.split():
        game.commit(game.plan(move))
    return game


@pytest.mark.parametrize(
    "word",
    [
        "chịu",
        "bó tay",
        "nói đáp án đi",
        "đáp án là gì?",
        "thoát đố",
        "đánh tiếp",
        "tiếp tục",
        "tiếp tục ván cờ",
        "Mây ơi, B10",
        "Mây ơi, mình đoán B10",
        "Quân ở B10",
        "Ô B10 đấy",
        "quay lại chơi",
        "tạm dừng",
    ],
)
def test_quiz_exit(match, word):
    match.hear("Đố mình")
    match.hear(word)
    assert not match.quiz and not match.game.history
    assert match.paused == (word == "tạm dừng")
    if "B10" in word:
        assert match.solved == 1


def test_shared_victim(match):
    match.game = position("H3E3 A7A6 C4C5 I7I6 B1C3 A6A5 C3D5 I6I5")
    match.positions = match.game.positions.copy()
    match.quiz = Puzzle("E3", ("E7",), True)
    match.hear("ăn tốt E7")
    assert match.reference() == "E3E7" and match.solved == 1


@pytest.mark.parametrize(
    "text,move",
    [
        ("H3. Sang E3.", "H3E3"),
        ("Pháo 2. Bình 5.", "H3E3"),
        ("p2 b5", "H3E3"),
        ("b3 bắt b10", "B3B10"),
        ("pháo b3 xơi b10", "B3B10"),
        ("B3 đớp B10", "B3B10"),
        ("ngựa 2 tiến 3", "H1G3"),
        ("m8t7", "B1C3"),
        ("p2b5", "H3E3"),
        ("tịnh 3 tiến 5", "G1E3"),
        ("pháo 2 bình lăm", "H3E3"),
        ("pháo b3 chém mã b10", "B3B10"),
        ("Pháo 2 bình 5 😊", "H3E3"),
    ],
)
def test_asr(text, move):
    assert classify(text, Game(), spoken=True) == ("move", move)


def test_commands(match):
    assert _mentioned_moves(match.game, "Bạn nên đi tuong 3 tien 5 nhé.") == {"G1E3"}
    for text, action in [
        ("goi y di may oi", "hint"),
        ("hoan tac di may oi", "undo"),
        ("chế độ huấn luyện viên", "role"),
    ]:
        assert classify(text, match.game)[0] == action
    for line in ["xe h3 ăn mã", "xe h3 ăn h8", "pháo b1 sang d2", "tốt b1 sang d2"]:
        assert "đang là" in match.interpret(line)[2]
    for job in [
        "kỹ sư",
        "bác sĩ",
        "lập trình viên",
        "giáo viên",
        "con gái",
        "fan cờ tướng",
        "khách",
    ]:
        assert introduction("Mình là " + job) is None
    assert match.interpret("Tỷ số bao nhiêu?")[0] == "reply"


def test_illegal_explanation(match):
    game = position(
        "H3E3 D10E9 E4E5 H8H6 E5E6 E7E6 A4A5 I10I8 A5A6 I8E8 A6A7 E6E5 G4G5 E5D5 G5G6 B8B5 G6G7 B5A5 I4I5 A5A3"
    )
    assert "chiếu" in explain_illegal(game, "E3A3")
    game = position("B3B2 A7A6 B2D2 I7I6")
    assert "D2" in explain_illegal(game, "C1E3")
    assert story_summary(game)
    assert "cung" in explain_illegal(Game(), "D1C2")
    assert "chéo" in explain_illegal(Game(), "E1F2")
    match.hear("H3 sang H9")
    assert "H8" in match.interpret("tại sao không đi được?")[2]
    match.game.end("red", "Chiếu bí")
    assert Puzzle.create(match.game, 0) is None
    assert "kết thúc" in match.interpret("Hoàn tác")[2]
    assert "thắng" in match.interpret("ai thắng?")[2]


def test_invitation_expiry(match):
    match.offered = True
    match.partner.note = Note(monotonic() - 10, "mời", invitation="hint")
    match.tick()
    assert not match.offered
    match.dialogue.invitation = match.command_version(), monotonic(), "hint"
    for reply in ["ừ, được", "ok nhé", "dc day"]:
        assert match.interpret(reply)[0] == "hint"
    for reply in ["k can dau", "ko can dau"]:
        assert match.interpret(reply)[0] == "decline_nudge"


def view_for(match):
    v = View.__new__(View)
    v.m = match
    v.entry = Mock()
    v.target = lambda event: event
    return v


def test_click_speech(match):
    view = view_for(match)
    view.click("H3")
    assert match.live.board()["selected"] == "H3"
    assert match.interpret("ăn mã")[1] == "H3H10"
    assert "ô" in match.interpret("ăn con kia")[2]
    for text in ["ăn con kia", "đừng đi sang E3", "sang E3?"]:
        match.hear(text)
        assert not match.game.history
    match.hear("sang E3", from_live=True)
    assert match.game.history[0] == "h3e3" and view.selected is None


def test_click_disambiguation(match):
    view = view_for(match)
    match.dialogue.options = match.command_version(), monotonic(), ("B1A3", "B1C3")
    assert match.choice_cells() == ("A3", "C3")
    view.click("B1")
    view.click("C3")
    assert match.game.history[0] == "b1c3"


def test_click_overrides_options(match):
    view = view_for(match)
    view.click("C1")
    match.hear("pháo sang giữa")
    assert view.selected is None
    assert match.choice_cells() == ("B3", "H3")
    view.click("C1")
    view.click("E3")
    assert match.game.history[0] == "c1e3"


def test_click_invalid_and_cancel(match):
    view = view_for(match)
    view.click("H3")
    view.click("H9")
    assert "H8" in match.feedback
    match.hear("Hủy")
    assert not view.selected and not match.game.history


def test_real_board_flip(match):
    import os

    if not os.environ.get("DISPLAY"):
        pytest.skip("Tk needs a display")
    view = View(match)
    try:
        view.window.withdraw()
        view.select("H3")
        view.flip_board()
        assert view.selected == "H3"
        match.hear("sang E3", from_live=True)
        view.flip_board()
        assert not view.selected
    finally:
        view.window.destroy()


def test_role_synonyms(match):
    for line, role in [
        ("chuyển sang vai đối thủ", "rival"),
        ("chơi như bạn bè", "friend"),
    ]:
        match.hear(line)
        assert match.role == role


def test_names_and_quiz_change(match):
    assert introduction("Mình tên là Minh đi") == "Minh"
    assert introduction("Mình tên là Nguyễn Thị Minh Anh") == "Nguyễn Thị Minh Anh"
    match.hear("Đổi tên mình thành Huy")
    assert match.dialogue.name == "Huy"
    match.hear("Đố mình")
    match.hear("Đố câu khác")
    assert match.quiz and match.quiz_index == 2


@pytest.fixture
def player(match, monkeypatch):
    """Run real turn transitions with deterministic local scoring and no Live worker."""

    def submit(fn, fen, legal, level):
        result = Future()
        result.set_result([] if fn is evaluate else [legal[0]])
        return result

    monkeypatch.setattr(match.pool, "submit", submit)
    monkeypatch.setattr(
        match.live, "start", Mock(side_effect=AssertionError("unexpected Live launch"))
    )
    return match


def test_journey_click_speech_undo(player):
    view = view_for(player)
    for command, expected in [("sang E3", "H3E3"), ("ăn mã", "H3H10")]:
        view.click("H3")
        player.hear("ăn con kia", from_live=True)
        assert not player.game.history and player.selected == "H3"
        player.hear(command, from_live=True)
        player.tick()
        assert len(player.game.history) == 2 and player.game.turns[0].move == expected
        player.hear("Hoàn tác")
        assert not player.game.history and not player.selected


def test_journey_unaccented(player):
    for command, expected in [("p2 b5", "H3E3"), ("phao 2 an ma h10", "H3H10")]:
        player.hear(command)
        player.tick()
        assert player.game.turns[0].move == expected
        player.hear("di lai di")
        assert not player.game.turns
    player.hear("tam dung ti")
    assert player.paused
    player.hear("tiep tuc di")
    assert not player.paused


def test_journey_rules(player):
    player.hear("H3 sang H9")
    assert "H8" in player.interpret("tại sao không đi được?")[2]
    player.hear("Con mã ở H10 có bị pháo H3 ăn không?")
    assert not player.game.history
    player.hear("Đố mình")
    player.hear("Mây ơi, B10")
    assert not player.game.history and player.solved == 1


@pytest.mark.parametrize(
    "winner,word", [("black", "Mây thắng"), ("red", "Bạn thắng"), ("draw", "hòa")]
)
def test_journey_endings(player, winner, word):
    player.game.end(winner, "Hòa" if winner == "draw" else "Chiếu bí")
    assert word in player.interpret("ai thắng?")[2]
    for cmd in ("Hoàn tác", "Đố mình", "H3 sang E3"):
        player.hear(cmd)
        assert player.game.result == winner and not player.quiz
    player.hear("ván mới")
    assert not player.game.result and not player.game.history


def test_journey_camera_pause_resume(player):
    now = monotonic()
    for i in range(12):
        player.mood.add("vui", now - 6 + i * 0.5)
    assert player.mood.observe(now, 1)["emotion_source"] == "camera"
    expired = player.mood.observe(now + 20, 1)
    assert expired["presence"] == "unknown" and expired["emotion_score"] is None
    player.hear("Đố mình")
    player.hear("tạm dừng")
    assert player.paused and player.quiz is None
    player.hear("quay lại rồi")
    assert not player.paused and player.quiz is None and not player.game.history


def test_journey_conversation(player):
    player.hear("Mình là Linh")
    for line in (
        "Mình là kỹ sư",
        "Tỷ số bao nhiêu?",
        "Xe của bạn chết rồi nhé",
        "Mã B10 với Mã H10 bên nào nguy hiểm hơn?",
    ):
        player.hear(line)
        assert player.dialogue.name == "Linh" and not player.game.history
    player.hear("Gọi mình là Nam nhé")
    assert player.dialogue.name == "Nam"
