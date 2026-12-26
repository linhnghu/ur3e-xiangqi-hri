"""Round 2 regressions with local boards and synthetic signals."""

import pytest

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
