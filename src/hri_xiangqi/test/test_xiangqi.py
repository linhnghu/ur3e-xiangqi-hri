"""Regression tests run without opening audio, ROS endpoints or a network socket."""

import itertools
import math
from concurrent.futures import Future
from random import Random
from time import monotonic
from unittest.mock import Mock, patch

import pytest

from hri_ur3e_sim.arm import Transfer, after, verified
from hri_ur3e_sim.layout import (
    CLEAR,
    HEIGHT,
    PARK,
    SITES,
    SURFACE,
    TILES,
    TOUCH,
    joints,
    trajectory,
)
from hri_xiangqi.game import Game, evaluate, rank_moves, reset_route
from hri_xiangqi.match import Match
from hri_xiangqi.speech import classify


def test_initial_board_and_legal_moves():
    g = Game()
    assert len(g.board) == 32 and len(g.legal) == 44 and g.red
    assert g.board['E1'] == 'K' and g.board['E10'] == 'k'
    assert set(g.board) == TILES.keys()
    for m in ('B3B10', 'H1G3', 'E4E5', 'I1I3', 'H3E3'):
        assert m in g.legal
    for m in ('E4D4', 'H3H8', 'E1F2', 'B1D2', 'E7E6', 'H3H11'):
        with pytest.raises(ValueError):
            g.plan(m)
    assert not g.history


def test_capture_removes_victim_before_attacker_and_keeps_identity():
    g = Game()
    turn = g.plan('B3B10')
    assert turn.steps == (Transfer('B10', 'B10', '@B10'), Transfer('B3', 'B3', 'B10'))
    g.commit(turn)
    assert len(g.board) == 31 and g.board['B10'] == 'C'
    g.commit(g.plan('A10B10'))
    assert g.board['B10'] == 'r' and g.positions['B3'] == '@B3' and g.positions['B10'] == '@B10'
    assert len(g.board) == 30 and g.red


def test_repetition():
    g = Game()
    for move in ['B1C3', 'B10C8', 'C3B1', 'C8B10'] * 2:
        g.commit(g.plan(move))
    assert g.result == 'draw' and not g.legal


@pytest.mark.parametrize(
    'fen,check',
    [
        ('4k4/3R1R3/4R4/9/9/9/9/9/9/4K4 b - - 0 1', True),
        ('4k4/3R1R3/9/9/4P4/9/9/9/9/4K4 b - - 0 1', False),
    ],
)
def test_no_legal_reply_loses_even_without_check(fen, check):
    with patch('hri_xiangqi.game.INITIAL', fen):
        g = Game()
        assert not g.legal and g.check == check
        assert g.result == 'red'


def test_generals_cannot_face_each_other():
    with patch('hri_xiangqi.game.INITIAL', '4k4/9/9/9/4R4/9/9/9/9/4K4 w - - 0 1'):
        g = Game()
        assert 'E6D6' not in g.legal


def test_reset_route_breaks_cycles_and_clears_trays():
    positions = {t: t for t in TILES}
    positions.update(A1='B1', B1='C1', C1='A1', B10='@B10', E4='E5')
    route = reset_route(positions)
    for step in route:
        positions = after(positions, step)
        assert len(set(positions.values())) == 32
    assert len(route) == 6 and positions == {t: t for t in TILES}


def test_game_and_model_agree_on_legal_replay():
    g = Game()
    rng = Random(2)
    for _ in range(52):
        if not g.legal:
            break
        turn = g.plan(rng.choice(g.legal))
        g.commit(turn)
        rows = g.fen.split()[0].split('/')
        for y, row in enumerate(reversed(rows), 1):
            letters = ''.join('.' * int(c) if c.isdigit() else c for c in row)
            assert letters == ''.join(g.board.get(x + str(y), '.') for x in 'ABCDEFGHI')
    positions = g.positions
    for step in reset_route(positions):
        positions = after(positions, step)
    assert all(t == cell for t, cell in positions.items())


@pytest.mark.parametrize(
    'cmd,expected',
    [
        ('E4 E5', 'E4E5'),
        ('Chuyển pháo H3 sang E3 giúp tôi', 'H3E3'),
        ('Pháo 2 bình 5', 'H3E3'),
        ('Pháo hai bình năm', 'H3E3'),
        ('Mã 2 tiến 3', 'H1G3'),
        ('Từ B3 sang B10', 'B3B10'),
        ('Hát ba sang E ba', 'H3E3'),
        ('B3→B10', 'B3B10'),
        ('Tốt E4 tới E5', 'E4E5'),
        ('Xe 1 tiến 1', 'I1I2'),
    ],
)
def test_commands(cmd, expected):
    assert classify(cmd, Game()) == ('move', expected)


@pytest.mark.parametrize(
    'cmd',
    [
        'Bạn nghĩ sao về H3 sang E3?',
        'Không đi H3 sang E3',
        'Đừng đánh Pháo 2 bình 5',
        'Nếu đi H3 E3 thì sao',
        'Gợi ý H3 sang E3',
        'H3 E3 hoặc B3 E3',
        'H3 E3 A1 A2',
    ],
)
def test_advice_and_negation_never_move(cmd):
    assert classify(cmd, Game())[0] != 'move'


def test_misheard_cannon_only_for_unique_spoken_notation():
    g = Game()
    assert classify('V2 bình 5', g)[0] == 'clarify'
    assert classify('V2 bình 5', g, spoken=True) == ('move', 'H3E3')
    with patch.object(g, 'notation', return_value={'C2=5': 'H3E3', 'R2=5': 'H6E6'}):
        assert classify('V2 bình 5', g, spoken=True)[0] == 'clarify'


def test_all_locations_reachable_and_speed_bounded():
    assert len(SITES) == 122
    for xy in SITES.values():
        for z in [TOUCH, CLEAR]:
            q = joints(*xy, z)
            assert all(abs(x) < 2 * math.pi for x in q)
            assert 0 < q[2] < math.pi
        path = trajectory(PARK, (*xy, CLEAR), 1.5)
        assert path[-1][1] < trajectory(PARK, (*xy, CLEAR), 0.75)[-1][1]
        for (a, t), (b, u) in itertools.pairwise(path):
            assert max(abs(x - y) for x, y in zip(a, b)) / (u - t) < 2.71
    with pytest.raises(ValueError):
        trajectory(PARK, (*SITES['I10'], CLEAR), 2)
    with pytest.raises(ValueError):
        joints(0.5, 0, 0.1)


def test_verification_detects_bystander_shift():
    p = {k: k for k in TILES}
    scene = {'held': '', 'pieces': {k: [*SITES[k], SURFACE + HEIGHT / 2, 1] for k in p}}
    assert verified(scene, p)
    scene['pieces']['A4'][0] += 0.003
    assert not verified(scene, p)
    with pytest.raises(ValueError):
        after(p, Transfer('H3', 'H3', 'H8'))


@pytest.fixture
def match():
    m = Match()
    m.live.ready = True
    m.live.send = Mock(return_value=True)

    def submit(fn, fen, legal, level):
        f = Future()
        f.set_result(
            [(move, -10 * i) for i, move in enumerate(legal)] if fn is evaluate else list(legal)
        )
        return f

    m.pool.submit = submit
    yield m
    m.close()


def test_gemini_conversation_never_dispatches_moves(match):
    m = match
    m.hear('Bạn nghĩ sao về Pháo H3 sang E3?')
    m.live.event('output', 'Đặt quân từ H3 sang E3')
    m.live.event('end')
    assert not m.busy and m.game.red
    m.hear('Vậy đi nước đó đi')
    assert m.game.history == ['h3e3']
    m.tick()
    request = m.live.selection.request
    m.live.event('decision', {'request': request - 1, 'option': 1})
    assert not m.choice.done()
    m.live.event('decision', {'request': request, 'option': 1})
    m.tick()
    m.live.event('decision', {'request': request, 'option': 1})
    m.tick()
    assert len(m.game.history) == 2 and m.provider == 'gemini_live'


def test_mood_and_manual_override(match):
    t = monotonic()
    for i in range(12):
        match.mood.add('buon', t - (11 - i) * 0.55)
    assert match.estimate()['level'] == 'easy'
    match.hear('Đừng nhường nữa')
    assert match.estimate()['level'] == 'hard'
    match.hear('Tự động')
    match.hear('Mình đang vui')
    assert match.estimate()['level'] == 'hard'


def test_undo_double_capture_and_reset(match):
    m = match
    m.hear('B3 sang B10')
    m.tick()
    sel = m.live.selection
    m.live.event('decision', {'request': sel.request, 'option': 1 + sel.moves.index('A10B10')})
    m.tick()
    assert len(m.game.board) == 30
    m.hear('Hoàn tác')
    assert m.game.red and not m.game.history and m.positions == {k: k for k in TILES}
    m.hear('Đầu hàng')
    m.hear('Dọn bàn')
    assert m.score['black'] == 1 and not m.game.result


def test_malformed_selection_fails_closed(match):
    match.hear('Pháo 2 bình 5')
    match.tick()
    sel = match.live.selection
    match.live.event('decision', {'request': sel.request, 'option': True})
    match.tick()
    assert match.failed and match.game.history == ['h3e3'] and not match.pending


def test_selection_timeout_cannot_retry_after_board_change(match):
    match.hear('E4E5')
    match.tick()
    match.choice.set_exception(TimeoutError())
    match.tick()
    match.epoch += 1
    match.choice.set_exception(TimeoutError())
    match.tick()
    assert match.failed and match.game.history == ['e4e5']


def test_no_commit_when_second_transfer_fails(match):
    arm = match.arm = Mock(error=None, task=None)
    arm.ready.return_value = True
    arm.start.side_effect = lambda *args, **kwargs: setattr(arm, 'task', True)

    def poll():
        arm.task = None
        if arm.start.call_count == 1:
            return True
        arm.error = 'dropped'
        return False

    arm.tick.side_effect = poll
    match.hear('B3B10')
    match.tick()
    assert not match.game.history and match.positions['B10'] == '@B10'
    match.tick()
    match.tick()
    assert arm.start.call_count == 2 and not match.game.history and match.failed
    assert not match.review and not match.rounds


def test_local_candidate_analysis():
    g = Game()
    g.commit(g.plan('H3E3'))
    for level in ('hard', 'normal', 'easy'):
        moves = rank_moves(g.fen, g.legal, level)
        assert moves and set(moves) <= set(g.legal)
