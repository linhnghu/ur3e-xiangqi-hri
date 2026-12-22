"""Per-turn training estimates, controlled expression input and no external services."""

import json
from concurrent.futures import Future
from time import monotonic
from unittest.mock import Mock

import pytest

from hri_xiangqi.adaptation import (
    INITIAL_ELO,
    MAX_ELO,
    MIN_ELO,
    MoodWindow,
    adapt,
    grade,
)
from hri_xiangqi.game import Game, candidates, complete_ranking, evaluate, rank_moves
from hri_xiangqi.match import Match

SCORES = [('H3E3', 70), ('B3E3', 65), ('H1G3', 15), ('E4E5', -40), ('I1I2', -300)]


def observe(labels, thinking=0, *, now=50, report=None):
    window = MoodWindow()
    for i, label in enumerate(labels):
        window.add(label, 50 - (len(labels) - i - 1) * 0.5)
    return window.observe(now, thinking, report)


@pytest.mark.parametrize(
    'labels',
    [
        [],
        ['khong_ro'] * 26,
        ['buon'] * 10,
        ['khong_ro'] * 14 + ['vui'] * 11,
    ],
)
def test_no_signal_short_or_low_coverage_never_biases_strength(labels):
    mood = observe(labels, thinking=80)
    assert mood['emotion_score'] is None
    assert adapt(mood, None, 'auto')['opponent_elo'] == INITIAL_ELO


def test_time_coverage_needs_independent_samples_and_fresh_face():
    mood = MoodWindow()
    for i in range(200):
        mood.add('buon', i / 100)
    assert mood.observe(2, 60)['emotion_score'] is None
    assert observe(['buon'] * 24, now=53)['emotion_score'] is None
    assert observe(['vui'] * 24, now=70)['total_samples'] == 0


def test_points_show_counts_and_no_single_frame_belief():
    neutral = observe(['binh_thuong'] * 18 + ['vui', 'buon'], 90)
    assert neutral['emotion_score'] == 50 and neutral['neutral_labels'] == 18
    assert not neutral['slow_adjustment']
    mixed = observe(['vui'] * 14 + ['binh_thuong'] * 6)
    assert mixed['emotion_score'] == 85 and mixed['emotion_reason'] == 'mixed'
    assert adapt(mixed, None, 'auto')['emotion_delta'] == 0
    labels = ['binh_thuong'] * 10 + ['buon'] * 10
    assert observe(labels)['emotion_score'] == 25
    thinking = observe(labels, thinking=22)
    assert thinking['emotion_score'] == 20 and thinking['slow_adjustment']


def test_explicit_report_priority_expiry_and_fresh_camera():
    labels = ['vui'] * 20
    data = observe(labels, report=('buon', 51))
    assert data['emotion_score'] == 0 and data['emotion_source'] == 'player'
    assert adapt(data, None, 'auto')['opponent_elo'] == 840
    assert observe(labels, now=51, report=('buon', 51))['emotion_score'] == 100


def test_player_estimate_is_independent_of_emotion_and_smoothing_has_no_wrong_sign():
    rating = grade(None, 'H3E3', SCORES)
    sad, happy = (observe([x] * 22) for x in ('buon', 'vui'))
    first = adapt(sad, rating, 'auto')
    second = adapt(sad, rating, 'auto', first)
    opposite = adapt(happy, rating, 'auto', second)
    lost = adapt(observe([]), rating, 'auto', opposite)
    player = rating['player_elo']
    assert player > INITIAL_ELO
    assert {r['player_elo'] for r in (first, second, opposite, lost)} == {player}
    assert first['opponent_elo'] == player - 180
    assert second['opponent_elo'] == player - 360
    assert opposite['opponent_elo'] == player + 180
    assert lost['opponent_elo'] == player


def test_elo_update_direction_reliability_and_limits():
    strong = weak = None
    hard = [('H3E3', 300)] + [(str(i), 0) for i in range(40)]
    assert grade(None, '3', hard)['rating_change'] < 0
    for i in range(30):
        strong = grade(strong, 'H3E3', SCORES)
        weak = grade(weak, 'I1I2', SCORES)
        assert 0 <= strong['rating_change'] <= 120
        assert -120 <= weak['rating_change'] <= 0
        assert strong['rated_moves'] == weak['rated_moves'] == i + 1
    assert MIN_ELO <= weak['player_elo'] < 1000
    assert 1500 < strong['player_elo'] <= MAX_ELO
    assert grade(strong, 'H3E3', SCORES, 'assisted')['rated_moves'] == 30
    assert grade(None, 'H3E3', SCORES[:2])['excluded'] == 'uninformative'
    assert grade(None, 'H3E3', [], 'forced')['rated_moves'] == 0
    assert grade(None, 'H3E3', [('H3E3', -99994), ('I1I2', -99999)])['rated_moves'] == 0


@pytest.mark.parametrize(
    ('mode', 'elo'),
    [('hard', 2600), ('normal', 1200), ('easy', 850), (600, 600), (1655, 1655), (2600, 2600)],
)
def test_manual_strength_never_drifts_with_emotion(mode, elo):
    for mood in ('buon', 'binh_thuong', 'vui'):
        data = adapt(observe([mood] * 15), None, mode)
        assert data['opponent_elo'] == elo and data['emotion_delta'] == 0
        assert data['level_source'] == 'manual'


def test_strength_changes_actual_candidates_and_never_gives_away_forced_mate():
    scores = [(str(i), -i * 10) for i in range(50)] + [('lost', -99998)]
    options = [candidates(scores, elo) for elo in range(600, 2601, 100)]
    first = [int(m[0]) for m in options]
    assert first == sorted(first, reverse=True) and len(set(first)) >= 7
    assert options[-1] == ['0'] and all('lost' not in group for group in options)
    assert candidates([('win', 99991), ('worse', 10)], 600) == ['win']
    assert candidates([('only', -99997)], 600) == ['only']


def test_incomplete_multipv_does_not_mix_depths_or_unverified_moves():
    lines = [
        'info depth 5 seldepth 6 multipv 1 score cp 10 time 40 pv h3e3',
        'info depth 5 seldepth 6 multipv 2 score mate -3 time 40 pv b3e3',
        'info depth 6 seldepth 7 multipv 1 score cp 95 time 80 pv b3e3',
        'info depth 6 seldepth 7 multipv 2 score cp 88 time 80 pv a2a9',
    ]
    assert complete_ranking(lines, ('B3E3', 'H3E3'), 2) == [('H3E3', 10), ('B3E3', -99997)]
    with pytest.raises(ValueError):
        complete_ranking(lines[2:], ('B3E3', 'H3E3'), 2)


def test_actual_stockfish_coverage_and_min_max():
    g = Game()
    scores = evaluate(g.fen, g.legal)
    assert set(dict(scores)) == set(g.legal) and len(scores) == len(g.legal)
    assert grade(None, scores[0][0], scores)['rating_change'] > 0
    assert grade(None, scores[-1][0], scores)['rating_change'] < 0
    g.commit(g.plan('H3E3'))
    assert len(rank_moves(g.fen, g.legal, 2600)) == 1
    assert set(rank_moves(g.fen, g.legal, 600)) <= set(g.legal)


@pytest.fixture
def match():
    m = Match()
    m.live.ready = True
    m.live.send = Mock(return_value=True)

    def submit(fn, fen, legal, level):
        future = Future()
        if fn is evaluate:
            future.set_result(SCORES)
        else:
            future.set_result(['H3E3'] if m.game.red else [legal[0]])
        return future

    m.pool.submit = Mock(side_effect=submit)
    yield m
    m.close()


def reply(m):
    m.live.event('decision', {'request': m.live.selection.request, 'option': 1})
    m.tick()


def test_commit_uses_before_fen_only_once_then_undo_restores_rating(match):
    m = match
    before = m.game.fen
    m.play('H3H8')
    assert not m.rounds and not m.review
    m.play('H3E3')
    assert m.pool.submit.call_args.args[1] == before and m.game.fen != before
    m.tick()
    rating = m.context['player_elo']
    assert rating > 1200 and len(m.rounds) == 1
    assert m.pool.submit.call_args.args[-1] == m.live.selection.position['target_elo'] == rating
    m.choice.set_exception(TimeoutError())
    m.tick()
    assert m.context['rated_moves'] == 1 and len(m.rounds) == 1
    reply(m)
    m.hear('Hoàn tác')
    assert m.context['player_elo'] == 1200 and not m.rounds
    m.play('I1I2')
    m.tick()
    assert m.context['player_elo'] < 1200
    reply(m)
    m.hear('Đầu hàng')
    m.hear('Ván mới')
    assert not m.rounds and m.context['rated_moves'] == 0 and m.score['black'] == 1


def test_hinted_move_and_manual_reselection_cannot_inflate_rating(match):
    m = match
    m.hear('Gợi ý')
    m.tick()
    m.play('H3E3')
    m.tick()
    assert m.context['grade']['excluded'] == 'assisted' and m.context['rated_moves'] == 0
    pending = m.choice
    m.hear('Chơi hết sức')
    m.tick()
    assert pending.cancelled() and m.live.selection.position['target_elo'] == 2600
    assert len(m.rounds) == 1 and m.context['rated_moves'] == 0
    m.hear('Tự động')
    m.tick()
    assert m.live.selection.position['target_elo'] == 1200


def test_addressed_self_report_can_be_revised_for_one_turn(match):
    m = match
    m.offline = True
    m.hear('Mây ơi. Mình đang buồn.')
    assert m.estimate()['emotion_score'] == 0
    m.hear('Nếu mình đang vui thì sao?')
    assert m.estimate()['emotion_score'] == 0
    m.hear('Mây ơi, mình thấy bình thường.')
    assert m.estimate()['emotion_score'] == 50
    m.hear('Mình đang vui.')
    m.play('H3E3')
    m.tick()
    assert m.rounds[-1]['applied_delta'] == 240
    assert m.estimate()['emotion_score'] is None


def test_late_grading_cannot_dispatch_a_move(match):
    m = match
    m.play('H3E3')
    m.epoch += 1
    m.tick()
    assert m.failed and not m.rounds and not m.choice and not m.pending


def test_missing_evaluation_skips_grading_without_blocking_play(match):
    m = match
    m.play('H3E3')
    m.review = Future()
    m.review.set_exception(ValueError('missing output'))
    m.tick()
    assert m.context['grade']['excluded'] == 'unavailable'
    assert m.context['player_elo'] == 1200 and m.live.selection


def test_debug_only_telemetry_and_frozen_emotion(match, capsys):
    m = match
    sent = []
    m.publish = sent.append
    m.tick()
    t = monotonic()
    for i in range(15):
        m.mood.add('buon', t - (14 - i) * 0.55)
    m.play('H3E3')
    m.mood.samples.clear()
    m.tick()
    assert m.context['emotion_score'] == 0 and m.context['opponent_elo'] < m.context['player_elo']
    assert 'player_elo' not in sent[-1]['adaptation']
    assert not capsys.readouterr().out
    m.debug = True
    m.set_level(1725)
    m.tick()
    packet = json.loads(capsys.readouterr().out.removeprefix('[Debug] '))
    assert packet['opponent_elo'] == 1725 and packet['turn'] == 1
    assert sent[-1]['adaptation']['opponent_elo'] == 1725
    assert not any('Elo' in line for _, line in m.dialogue.lines)
