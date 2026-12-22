"""Local, per-game Xiangqi ratings. These are training estimates, not ladder ratings."""

import json
import re
from collections import Counter, deque
from math import log10
from pathlib import Path

from hri_live_voice.player import ExpressionWindow, normalize

MIN_ELO, INITIAL_ELO, MAX_ELO = 600, 1200, 2600
WINDOW = 15
LABELS = ('vui', 'binh_thuong', 'buon')
VISUAL_LABELS = ('vui', 'ngac_nhien', 'binh_thuong', 'cang_thang', 'buon')
CHANNEL_WEIGHTS = {'visual': 0.40, 'speech': 0.35, 'prosody': 0.15, 'pacing': 0.10}
SPEECH_TTL = 90
PROSODY_TTL = 90
BEHAVIOR_TTL = 180
SMOOTHED_SOURCES = frozenset(('camera', 'multimodal', 'speech', 'prosody', 'pacing'))

_REPORT_MAP = {
    'vui': (100, 'vui', 'flow'),
    'binh_thuong': (50, 'binh_thuong', 'balanced'),
    'buon': (0, 'buon', 'frustrated'),
    'cang_thang': (15, 'buon', 'frustrated'),
    'met': (25, 'buon', 'tired'),
    'chan': (35, 'binh_thuong', 'bored'),
}

_SENTIMENT_CUES = (
    (
        88,
        'hao_hung',
        (
            'haha',
            'hihi',
            'hehe',
            'hay qua',
            'tuyet voi',
            'da qua',
            'dinh qua',
            'vui qua',
            'thich qua',
            'xuat sac',
            'chat qua',
            'may gioi qua',
            'may vui tinh',
            'chieu tuong ne',
            'an roi',
        ),
    ),
    (
        74,
        'tich_cuc',
        (
            'hay nhi',
            'hay day',
            'thu vi',
            'duoc day',
            'on day',
            'tiep nao',
            'choi tiep nao',
            'kich tinh',
            'vui nhi',
            'cam on may',
        ),
    ),
    (
        18,
        'cang_thang',
        (
            'kho qua',
            'bi qua',
            'toang roi',
            'chet roi',
            'mat quan roi',
            'sai roi',
            'te qua',
            'thua mat',
            'bo tay',
            'nan qua',
            'uc che',
            'cay qua',
            'nham roi',
            'khong biet di',
            'dau dau',
        ),
    ),
    (
        25,
        'met',
        ('met qua', 'hoi met', 'buon ngu', 'moi mat'),
    ),
    (
        32,
        'chan',
        ('chan qua', 'de qua', 'nhat qua', 'buon te', 'khong vui'),
    ),
    (
        35,
        'cang_thang',
        ('haiz', 'troi oi', 'oi troi', 'kho nhi', 'cang qua', 'cang nhi'),
    ),
)


def clamp(value, low=MIN_ELO, high=MAX_ELO):
    return max(low, min(high, value))


def speech_sentiment(text):
    """Score Vietnamese conversational affect cues. Return None for neutral moves or questions."""
    if not text or not isinstance(text, str):
        return None
    plain = normalize(text).rstrip('.,?!…').strip()
    if not plain or re.match(r'^(?:ban|may) co ', plain):
        return None
    hits = []
    for score, tag, phrases in _SENTIMENT_CUES:
        for phrase in phrases:
            if re.search(rf'\b{re.escape(phrase)}\b', plain):
                hits.append((score, tag))
                break
    if not hits:
        return None
    avg_score = round(clamp(sum(s for s, _ in hits) / len(hits), 5, 95))
    strongest_tag = max(hits, key=lambda item: abs(item[0] - 50))[1]
    return avg_score, strongest_tag


def _recency_average(entries, now, ttl):
    recent = [(t, score, tag) for t, score, tag in entries if 0 <= now - t <= ttl]
    if not recent:
        return None, ''
    total_w = 0.0
    total_s = 0.0
    for t, score, _ in recent:
        age = max(0.0, now - t)
        w = max(0.3, 1.0 - 0.65 * (age / max(1.0, float(ttl))))
        total_w += w
        total_s += w * score
    return round(clamp(total_s / total_w, 0, 100)), recent[-1][2]


class MoodWindow(ExpressionWindow):
    """Multimodal rolling affect window fusing visual, speech, prosody and pacing cues."""

    def __init__(self):
        super().__init__()
        self.speech_samples = deque(maxlen=20)
        self.prosody_samples = deque(maxlen=20)
        self.behavior_events = deque(maxlen=20)

    def add_speech(self, score, now, tag=''):
        self.speech_samples.append((float(now), clamp(float(score), 0, 100), str(tag)))

    def add_prosody(self, score, now, tag=''):
        self.prosody_samples.append((float(now), clamp(float(score), 0, 100), str(tag)))

    def add_behavior(self, kind, now):
        self.behavior_events.append((float(now), str(kind)))

    def observe(
        self,
        now,
        thinking,
        report=None,
        *,
        baseline_think=None,
        last_grade=None,
        material_diff=0.0,
        in_check=False,
    ):
        recent = [(t, label) for t, label in self.samples if 0 <= now - t <= WINDOW]
        valid = [(t, label) for t, label in recent if label in VISUAL_LABELS]
        away_labels = sum(label == 'mat_tap_trung' for _, label in recent)
        counts = Counter(label for _, label in valid)
        n = len(valid)
        span = valid[-1][0] - valid[0][0] if valid else 0
        tail = [label for _, label in valid[-5:]]
        visual_score = None
        visual_hint = 'khong_ro'
        visual_reason = 'no_signal'
        slow = False
        if valid and now - valid[-1][0] <= 2:
            if n < 10 or span < 5:
                visual_reason = 'warming'
            elif n < 0.6 * len(recent):
                visual_reason = 'unclear'
            else:
                valence = (
                    counts['vui']
                    + 0.5 * counts['ngac_nhien']
                    - 0.8 * counts['cang_thang']
                    - counts['buon']
                )
                visual_score = round(clamp(50 + 50 * valence / n, 0, 100))
                neg_tail = sum(lbl in ('buon', 'cang_thang') for lbl in tail)
                pos_tail = sum(lbl in ('vui', 'ngac_nhien') for lbl in tail)
                if baseline_think is None and last_grade is None:
                    slow = thinking >= 22 and 0 < visual_score <= 35 and neg_tail >= 3
                    if slow:
                        visual_score = max(0, visual_score - 5)
                visual_hint, visual_reason = 'binh_thuong', 'balanced'
                if visual_score > 60 or visual_score < 40:
                    if visual_score > 60 and pos_tail >= 3:
                        visual_hint, visual_reason = 'vui', 'stable'
                    elif visual_score < 40 and neg_tail >= 3:
                        visual_hint, visual_reason = 'buon', 'stable'
                    else:
                        visual_reason = 'mixed'

        speech_score, speech_tag = _recency_average(self.speech_samples, now, SPEECH_TTL)
        prosody_score, prosody_tag = _recency_average(self.prosody_samples, now, PROSODY_TTL)

        behaviors = [kind for t, kind in self.behavior_events if 0 <= now - t <= BEHAVIOR_TTL]
        b_counts = Counter(behaviors)
        pacing_score = None
        pacing_tag = 'balanced'
        if behaviors or (baseline_think is not None and thinking > 0) or away_labels >= 6:
            p_score = 50.0
            ratio = thinking / max(4.0, float(baseline_think)) if baseline_think is not None and thinking > 0 else None
            graded = bool(last_grade and not last_grade.get('excluded'))
            loss_cp = last_grade.get('loss_cp') if graded else None
            ch_elo = (last_grade.get('challenge_elo') or 0) if graded else 0
            mate_swing = bool(last_grade.get('mate_swing')) if last_grade else False
            if ratio is not None and ratio >= 1.4:
                if (
                    in_check
                    or mate_swing
                    or (loss_cp is not None and loss_cp >= 180)
                    or b_counts['hint'] > 0
                    or b_counts['undo'] > 0
                ):
                    p_score -= 22.0
                    pacing_tag = 'frustrated'
                elif (loss_cp is not None and loss_cp <= 30) or ch_elo >= 1400:
                    p_score += 20.0
                    pacing_tag = 'flow'
            elif (
                ratio is not None
                and ratio <= 0.45
                and thinking <= 5
                and (
                    mate_swing
                    or (loss_cp is not None and loss_cp >= 150)
                    or b_counts['fast_blunder'] > 0
                    or b_counts['undo'] >= 2
                )
            ):
                p_score -= 18.0
                pacing_tag = 'bored'
            p_score -= min(20.0, 7.0 * b_counts['undo'])
            p_score -= min(15.0, 5.0 * b_counts['hint'])
            p_score -= min(20.0, 10.0 * b_counts['blunder'])
            if b_counts['fast_blunder']:
                p_score -= min(25.0, 15.0 * b_counts['fast_blunder'])
                pacing_tag = 'bored'
            p_score += min(20.0, 12.0 * b_counts['quiz_solved'])
            p_score += min(20.0, 12.0 * b_counts['brilliant'])
            if b_counts['slow_flow']:
                p_score += min(25.0, 18.0 * b_counts['slow_flow'])
                pacing_tag = 'flow'
            if away_labels >= 6:
                p_score -= 15.0
                if pacing_tag == 'balanced':
                    pacing_tag = 'bored'
            if material_diff <= -6.0:
                p_score -= 8.0
            elif material_diff >= 5.0:
                p_score += 6.0
            pacing_score = round(clamp(p_score, 0, 100))

        raw_channels = {
            'visual': visual_score,
            'speech': speech_score,
            'prosody': prosody_score,
            'pacing': pacing_score,
        }
        active = {k: v for k, v in raw_channels.items() if v is not None}
        weight_sum = sum(CHANNEL_WEIGHTS[k] for k in active)
        eff_weights = {
            k: round(CHANNEL_WEIGHTS[k] / weight_sum, 3) if k in active and weight_sum > 0 else 0.0
            for k in CHANNEL_WEIGHTS
        }
        channels = {
            'visual': {
                'score': visual_score,
                'weight': eff_weights['visual'],
                'active': visual_score is not None,
                'detail': visual_hint if visual_score is not None else visual_reason,
            },
            'speech': {
                'score': speech_score,
                'weight': eff_weights['speech'],
                'active': speech_score is not None,
                'detail': speech_tag,
            },
            'prosody': {
                'score': prosody_score,
                'weight': eff_weights['prosody'],
                'active': prosody_score is not None,
                'detail': prosody_tag,
            },
            'pacing': {
                'score': pacing_score,
                'weight': eff_weights['pacing'],
                'active': pacing_score is not None,
                'detail': pacing_tag,
            },
        }

        affect_state = 'balanced'
        if report and now < report[1]:
            source = 'player'
            reason = 'reported'
            score, hint, affect_state = _REPORT_MAP.get(report[0], (50, 'binh_thuong', 'balanced'))
        elif not active:
            score, source, hint, reason = None, 'default', 'khong_ro', visual_reason
        elif list(active.keys()) == ['visual']:
            score, source, hint, reason = visual_score, 'camera', visual_hint, visual_reason
        else:
            score = round(sum(CHANNEL_WEIGHTS[k] * active[k] for k in active) / weight_sum)
            source = 'multimodal' if len(active) >= 2 else next(iter(active))
            hint = 'vui' if score > 60 else 'buon' if score < 40 else 'binh_thuong'
            reason = 'fused' if len(active) >= 2 else ('stable' if hint != 'binh_thuong' else 'balanced')

        if source != 'player':
            if speech_tag == 'met' or (prosody_tag == 'tram' and pacing_tag != 'flow' and score is not None and score <= 45):
                affect_state = 'tired'
            elif speech_tag == 'chan' or pacing_tag == 'bored' or (away_labels >= 6 and (score is None or score < 55)):
                affect_state = 'bored'
            elif (score is not None and score < 40) or counts['cang_thang'] >= 4 or pacing_tag == 'frustrated':
                affect_state = 'frustrated'
            elif (score is not None and score >= 60) or (pacing_tag == 'flow' and (score is None or score >= 45)):
                affect_state = 'flow'
            else:
                affect_state = 'balanced'

        return {
            'samples': n,
            'total_samples': len(recent),
            'smiles': counts['vui'],
            'sad_labels': counts['buon'],
            'neutral_labels': counts['binh_thuong'],
            'tense_labels': counts['cang_thang'],
            'surprise_labels': counts['ngac_nhien'],
            'away_labels': away_labels,
            'span_seconds': round(span, 1),
            'thinking_seconds': int(max(0, thinking)),
            'slow_adjustment': slow,
            'emotion_score': score,
            'emotion_source': source,
            'emotion_reason': reason,
            'expression_hint': hint,
            'affect_state': affect_state,
            'channels': channels,
        }


def challenge(scores):
    """Internal item difficulty from the fraction of moves within 60 cp of best."""
    good = sum(scores[0][1] - value <= 60 for _, value in scores)
    return clamp(round(1200 + 400 * log10((len(scores) - good + 1) / (good + 1))), 850, 1950)


def expected(elo, difficulty):
    return 1 / (1 + 10 ** ((difficulty - elo) / 400))


def quality(loss):
    # Ignore tiny engine disagreements. Past 240 cp a blunder must never
    # increase the rating, even if very few moves were good.
    return clamp((240 - loss) / 230, 0, 1) ** 2


def grade(previous, move, scores, skip=''):
    """Compare the chosen red move and the best move at the same depth and FEN."""
    before = previous['player_elo'] if previous else INITIAL_ELO
    count = previous['rated_moves'] if previous else 0
    result = {
        'move': move,
        'player_elo': before,
        'rated_moves': count,
        'rating_change': 0,
        'loss_cp': None,
        'challenge_elo': None,
        'quality': None,
        'expected': None,
        'excluded': skip,
    }
    if skip:
        return result
    table = dict(scores)
    if move not in table or len(table) < 2:
        result['excluded'] = 'unavailable'
        return result
    best = scores[0][1]
    if best - scores[-1][1] <= 60 or best < -90000:
        result['excluded'] = 'uninformative'
        return result
    # All winning mate lines get full credit. Mate distance is not a cp score.
    loss = 0 if table[move] > 90000 else best - table[move]
    difficulty = challenge(scores)
    actual, predicted = quality(loss), expected(before, difficulty)
    k = 200 if count < 5 else 120
    after = clamp(before + clamp(round(k * (actual - predicted)), -120, 120))
    result.update(
        player_elo=after,
        rated_moves=count + 1,
        rating_change=after - before,
        loss_cp=loss if loss < 90000 else None,
        mate_swing=loss >= 90000,
        challenge_elo=difficulty,
        quality=round(actual, 3),
        expected=round(predicted, 3),
    )
    return result


def adapt(observation, rating, override, previous=None):
    """Freeze one reply. Recomputing it never advances the per-turn limiter."""
    player = rating['player_elo'] if rating else INITIAL_ELO
    score = observation['emotion_score']
    hint = observation['expression_hint']
    source = observation['emotion_source']
    affect = observation.get('affect_state', 'balanced')
    delta = 0
    if hint == 'vui':
        delta = 6 * (score - 60)
    elif hint == 'buon':
        delta = -9 * (40 - score)
    if override == 'auto' and source != 'default':
        if affect == 'bored' and delta == 0:
            delta = 100
        elif affect == 'tired' and score is not None and score < 45 and delta > -120:
            delta = -120
    auto_level = 'easy' if delta < 0 else 'hard' if delta > 0 else 'normal'
    target = clamp(player + delta)
    applied, level = target, auto_level
    if override != 'auto':
        source = 'manual'
        if isinstance(override, int):
            target = clamp(override)
            level = 'easy' if target < 1100 else 'hard' if target >= 1800 else 'normal'
        else:
            target = {'easy': clamp(min(player - 350, 900)), 'normal': player, 'hard': MAX_ELO}[override]
            level = override
        applied = target
    elif source in SMOOTHED_SOURCES and delta:
        # Smooth only the emotional adjustment. A change in sign or a lost
        # signal must not carry a handicap over from the opposite mood.
        last = 0
        if previous and previous['level_source'] in SMOOTHED_SOURCES:
            last = previous['opponent_elo'] - previous['player_elo']
        if last * delta < 0:
            last = 0
        applied = clamp(player + clamp(delta, last - 180, last + 180))
    return dict(
        **observation,
        player_elo=player,
        rated_moves=rating['rated_moves'] if rating else 0,
        emotion_delta=delta if override == 'auto' else 0,
        target_elo=target,
        opponent_elo=applied,
        applied_delta=applied - player,
        level=level,
        auto_level=auto_level,
        level_source=source,
        mode=override,
    )


def load_profile(path):
    """Load persisted local player rating, name, quiz score and optional episodic memory."""
    default = {'name': '', 'player_elo': INITIAL_ELO, 'rated_moves': 0, 'solved': 0}
    if not path:
        return default
    target = Path(path)
    if not target.is_file():
        return default
    try:
        raw = json.loads(target.read_text(encoding='utf-8'))
        if not isinstance(raw, dict):
            return default
        name = raw.get('name', '')
        elo = raw.get('player_elo', INITIAL_ELO)
        rated = raw.get('rated_moves', 0)
        solved = raw.get('solved', 0)
        profile = {
            'name': name.strip()[:16] if isinstance(name, str) else '',
            'player_elo': clamp(elo) if type(elo) is int else INITIAL_ELO,
            'rated_moves': max(0, rated) if type(rated) is int else 0,
            'solved': max(0, solved) if type(solved) is int else 0,
        }
        last_opening = raw.get('last_opening', '')
        games_played = raw.get('games_played', 0)
        wins = raw.get('wins', 0)
        losses = raw.get('losses', 0)
        draws = raw.get('draws', 0)
        has_episodic = (
            (isinstance(last_opening, str) and bool(last_opening.strip()))
            or (type(games_played) is int and games_played > 0)
            or (type(wins) is int and wins > 0)
            or (type(losses) is int and losses > 0)
            or (type(draws) is int and draws > 0)
        )
        if has_episodic:
            profile.update(
                last_opening=last_opening.strip()[:32] if isinstance(last_opening, str) else '',
                games_played=max(0, games_played) if type(games_played) is int else 0,
                wins=max(0, wins) if type(wins) is int else 0,
                losses=max(0, losses) if type(losses) is int else 0,
                draws=max(0, draws) if type(draws) is int else 0,
            )
        return profile
    except (OSError, ValueError):
        return default


def save_profile(
    path,
    *,
    player_elo=INITIAL_ELO,
    rated_moves=0,
    name='',
    solved=0,
    last_opening='',
    games_played=0,
    wins=0,
    losses=0,
    draws=0,
):
    """Atomically persist local player profile inside runtime directory."""
    if not path:
        return
    target = Path(path)
    payload = {
        'name': (name or '').strip()[:16],
        'player_elo': clamp(int(player_elo)),
        'rated_moves': max(0, int(rated_moves)),
        'solved': max(0, int(solved)),
    }
    clean_opening = (last_opening or '').strip()[:32]
    gp, w, lo, d = max(0, int(games_played)), max(0, int(wins)), max(0, int(losses)), max(0, int(draws))
    if clean_opening or gp or w or lo or d:
        payload.update(
            last_opening=clean_opening,
            games_played=gp,
            wins=w,
            losses=lo,
            draws=d,
        )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix('.tmp')
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(target)
    except OSError:
        pass
