"""Round 2 regressions with local boards and synthetic signals."""

import pytest

from time import monotonic

from hri_xiangqi.coach import Puzzle, explain_illegal, story_summary
from hri_xiangqi.dialogue import introduction
from hri_xiangqi.match import Note
from hri_xiangqi.speech import _mentioned_moves, classify
from hri_xiangqi.game import Game
from hri_xiangqi.match import Match
from hri_xiangqi.speech import discussed


@pytest.fixture
def match():
    m = Match(offline=True)
    yield m
    m.close()


@pytest.mark.parametrize("line", ["Pháo H3 với Pháo B3 con nào mạnh hơn?", "Mã B10 với Mã H10 bên nào nguy hiểm hơn?"])
def test_compare(match, line):
    assert "HỢP LỆ" not in discussed(match.game, line)
    match.live.remember(line)
    assert not match.reference()


def test_passive_capture():
    fact = discussed(Game(), "Con mã ở H10 có bị pháo H3 ăn không?")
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


@pytest.mark.parametrize("word", ["chịu", "bó tay", "nói đáp án đi", "đáp án là gì?", "thoát đố",
                                  "đánh tiếp", "tiếp tục", "tiếp tục ván cờ", "Mây ơi, B10",
                                  "Mây ơi, mình đoán B10", "tạm dừng"])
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


@pytest.mark.parametrize("text,move", [
    ("H3. Sang E3.", "H3E3"), ("Pháo 2. Bình 5.", "H3E3"), ("p2 b5", "H3E3"),
    ("b3 bắt b10", "B3B10"), ("pháo b3 xơi b10", "B3B10"), ("B3 đớp B10", "B3B10"),
    ("ngựa 2 tiến 3", "H1G3")])
def test_asr(text, move):
    assert classify(text, Game(), spoken=True) == ("move", move)


def test_commands(match):
    assert _mentioned_moves(match.game, "Bạn nên đi tuong 3 tien 5 nhé.") == {"G1E3"}
    for text, action in [("goi y di may oi", "hint"), ("hoan tac di may oi", "undo"),
                         ("chế độ huấn luyện viên", "role")]:
        assert classify(text, match.game)[0] == action
    for line in ["xe h3 ăn h8", "pháo b1 sang d2", "tốt b1 sang d2"]:
        assert "đang là" in match.interpret(line)[2]
    for job in ["kỹ sư", "bác sĩ", "lập trình viên", "giáo viên", "con gái", "fan cờ tướng", "khách"]:
        assert introduction("Mình là " + job) is None
    assert match.interpret("Tỷ số bao nhiêu?")[0] == "reply"


def test_illegal_explanation(match):
    game = position("H3E3 D10E9 E4E5 H8H6 E5E6 E7E6 A4A5 I10I8 A5A6 I8E8 A6A7 E6E5 G4G5 E5D5 G5G6 B8B5 G6G7 B5A5 I4I5 A5A3")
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
    match.partner.note = Note(monotonic()-10, "mời", invitation="hint")
    match.tick()
    assert not match.offered
    match.dialogue.invitation = match.command_version(), monotonic(), "hint"
    for reply in ["ừ, được", "ok nhé"]:
        assert match.interpret(reply)[0] == "hint"
    assert match.interpret("k can dau")[0] == "decline_nudge"
