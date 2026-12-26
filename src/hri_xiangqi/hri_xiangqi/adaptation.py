"""Local, per-game Xiangqi ratings. These are training estimates, not ladder ratings."""

import json
import re
from collections import Counter, deque
from math import isfinite, log10
from pathlib import Path

from hri_live_voice.player import ExpressionWindow, normalize

from . import MAX_MESSAGE_CHARS

MIN_ELO, INITIAL_ELO, MAX_ELO = 600, 1200, 2600
MAX_STEP_DELTA = 120
WINDOW = 15
LABELS = ('vui', 'binh_thuong', 'buon')
VISUAL_LABELS = (
    'vui',
    'ngac_nhien',
    'tap_trung',
    'binh_thuong',
    'lo_lang',
    'cang_thang',
    'buon',
    'met_moi',
)
CHANNEL_WEIGHTS = {'visual': 0.40, 'speech': 0.35, 'prosody': 0.0, 'pacing': 0.10}
VALENCE_WEIGHTS = {'visual': 0.45, 'speech': 0.40, 'prosody': 0.0, 'pacing': 0.10}
AROUSAL_WEIGHTS = {'visual': 0.25, 'speech': 0.20, 'prosody': 0.35, 'pacing': 0.20}
TAG_TTL = 30
SPEECH_TTL = 90
PROSODY_TTL = 90
BEHAVIOR_TTL = 180
SMOOTHED_SOURCES = frozenset(('camera', 'multimodal', 'speech', 'prosody', 'pacing'))

_REPORT_VA = {
    'vui': (0.90, 0.45),
    'phan_khich': (0.88, 0.85),
    'ngac_nhien': (0.25, 0.80),
    'tap_trung': (0.05, 0.15),
    'binh_thuong': (0.00, 0.00),
    'boi_roi': (-0.15, 0.35),
    'lo_lang': (-0.62, 0.70),
    'buon': (-0.90, -0.45),
    'cang_thang': (-0.65, 0.70),
    'met': (-0.45, -0.80),
    'chan': (-0.30, -0.75),
}
_TAG_AROUSAL = {
    'phan_khich': 0.85,
    'hao_hung': 0.75,
    'ngac_nhien': 0.80,
    'tich_cuc': 0.35,
    'boi_roi': 0.35,
    'lo_lang': 0.70,
    'cang_thang': 0.70,
    'met': -0.80,
    'chan': -0.70,
    'tram': -0.60,
    'excited': 0.85,
    'surprised': 0.80,
    'flow': 0.40,
    'focused': 0.15,
    'confused': 0.30,
    'anxious': 0.70,
    'frustrated': 0.65,
    'bored': -0.60,
    'balanced': 0.00,
    'binh_thuong': 0.00,
}

_REPORT_MAP = {
    'vui': (100, 'vui', 'flow'),
    'phan_khich': (95, 'vui', 'excited'),
    'ngac_nhien': (64, 'binh_thuong', 'surprised'),
    'binh_thuong': (50, 'binh_thuong', 'balanced'),
    'boi_roi': (44, 'binh_thuong', 'confused'),
    'lo_lang': (22, 'buon', 'anxious'),
    'buon': (0, 'buon', 'frustrated'),
    'cang_thang': (15, 'buon', 'frustrated'),
    'met': (25, 'buon', 'tired'),
    'chan': (35, 'binh_thuong', 'bored'),
}

_SENTIMENT_CUES = (
    (
        92,
        'phan_khich',
        (
            'qua dinh',
            'suong qua',
            'thang chac roi',
            'phê qua',
            'phe qua',
            'chuan qua dinh',
            'tuyet cu meo',
        ),
    ),
    (
        88,
        'hao_hung',
        (
            'haha',
            'hihi',
            'hehe',
            'hay qua',
            'tuyet voi',
            'tuyet qua',
            'gioi qua',
            'vui the',
            'thich the',
            'da qua',
            'dinh qua',
            'vui qua',
            'thich qua',
            'xuat sac',
            'chat qua',
            'may gioi qua',
            'may vui tinh',
            'vui tinh',
            'ngon lanh',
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
            'tu tin',
            'thang chac',
            'duoc day',
            'on day',
            'tiep nao',
            'choi tiep nao',
            'kich tinh',
            'vui nhi',
            'cam on may',
            'de thuong qua',
            'do cang',
            'bot cang',
            'het buon',
            'khoe hon roi',
        ),
    ),
    (
        64,
        'ngac_nhien',
        ('ua', 'o hay', 'bat ngo qua', 'troi dat', 'khong ngo', 'ao that'),
    ),
    (
        42,
        'boi_roi',
        ('boi roi', 'roi qua', 'lu qua', 'kho hieu', 'phan van', 'khong hieu sao', 'chua hieu'),
    ),
    (
        24,
        'lo_lang',
        ('lo qua', 'hoi hop', 'so mat', 'run qua', 'so qua', 'lo lang'),
    ),
    (
        18,
        'cang_thang',
        (
            'kho qua',
            'kho the',
            'bi qua',
            'toang roi',
            'chet roi',
            'mat quan roi',
            'bi mat roi',
            'mat roi',
            'sai roi',
            'te qua',
            'thua mat',
            'thua roi',
            'buon qua',
            'cang thang qua',
            'bo tay',
            'nan qua',
            'nan ghe',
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
        ('met qua', 'hoi met', 'buon ngu', 'moi mat', 'oai qua', 'duoi suc'),
    ),
    (
        32,
        'chan',
        ('chan vcl', 'chan vl', 'ez qua', 'ez vl', 'nhat nheo', 'chan qua', 'chan the', 'de qua', 'nhat qua', 'buon te', 'khong vui', 'chang vui'),
    ),
    (
        35,
        'cang_thang',
        ('haiz', 'troi oi', 'oi troi', 'kho nhi', 'cang qua', 'cang nhi', 'khong hay', 'chang hay'),
    ),
)

_NEGATION_PREFIX = re.compile(r'\b(?:khong|ko|chang|chua|dau)(?: he| co gi| co)?\s+$')
_NEUTRAL_CMD_RE = re.compile(
    r'^(?:(?:may oi|ban oi)\s+)?'
    r'(?:(?:phao|ma|xe|tot|chot|tuong|si|voi)\s+[1-9]\s+(?:tien|tan|len|binh|ngang|thoai|lui)\s+[1-9]|'
    r'[a-i](?:10|[1-9])\s*(?:sang|den|toi|qua|->|-)?\s*[a-i](?:10|[1-9])|'
    r'(?:an|bat) (?:con |quan )?(?:phao|ma|xe|tot|chot|tuong|si|voi)|(?:len|tien) ma (?:ben )?(?:trai|phai)|'
    r'hoan tac|di lai|goi y|don ban|xep lai ban|van moi|dau hang|xin thua|do minh|dap an|'
    r'tat loa|bat loa|tiep tuc|choi lai|choi het suc|choi can bang|nhuong minh|tu dong|'
    r'ben trai|ben phai|ok|duoc|u|um|vang|co|khong)'
    r'(?:\s+(?:di|nhe|nha|may|ban|a|voi))?$'
)


def clamp(value, low=MIN_ELO, high=MAX_ELO):
    return max(low, min(high, value))


def speech_sentiment_details(text, *, use_onnx=True):
    """Analyze Vietnamese conversational affect with negation-aware lexicon + optional INT8 ONNX."""
    if not text or not isinstance(text, str):
        return None
    text = text.strip()[:MAX_MESSAGE_CHARS]
    plain = normalize(text).rstrip('.,?!…').strip()
    if not plain or re.match(r'^(?:ban|may) co ', plain) or _NEUTRAL_CMD_RE.fullmatch(plain):
        return None
    # Preserve Vietnamese distinctions before the accent-insensitive pass.
    masked = re.sub(r'\b(?:mát rồi|ồn đấy|để qua|đá qua)\b', '…', text.casefold())
    plain = normalize(masked).rstrip('.,?!…').strip()
    # A lost piece or an opponent's mistake is a board fact. Keep explicit
    # reactions elsewhere in the sentence, but do not infer mood from the fact.
    filtered = re.sub(
        r'\b(?:(?:bi|vua bi) (?:an|bat)|(?:cua )?(?:ban|may|doi thu|den) (?:chet|sai)|'
        r'(?:ban|may|doi thu|den) (?:vua )?an roi|song xe doat soai|tuong xuat cung|phao dau ma doi|'
        r'(?:bat|an) chet (?:con |quan )?(?:ma|phao|xe|tot|si|tuong))\b', '…', plain
    )
    factual = masked != text.casefold() or filtered != plain
    plain = filtered
    hits = []
    for score, tag, phrases in _SENTIMENT_CUES:
        for phrase in phrases:
            match = re.search(rf'\b{re.escape(phrase)}\b', plain)
            if not match:
                continue
            prefix = plain[: match.start()]
            if phrase == 'te qua' and prefix.endswith('buon '):
                continue  # "buồn tẻ quá" describes boredom, not "tệ quá".
            if not phrase.startswith(('khong', 'chang', 'het', 'do ', 'bot ')) and _NEGATION_PREFIX.search(prefix):
                if phrase in ('kich tinh', 'thu vi'):
                    hits.append((35, 'chan'))
                else:
                    hits.append((30, 'cang_thang') if score >= 65 else (55, 'binh_thuong'))
            else:
                hits.append((score, tag))
            break
    if hits:
        avg_score = round(clamp(sum(s for s, _ in hits) / len(hits), 5, 95))
        strongest_tag = max(hits, key=lambda item: abs(item[0] - 50))[1]
        return {
            'score': int(avg_score),
            'tag': strongest_tag,
            'valence': round(clamp((avg_score - 50.0) / 50.0, -1.0, 1.0), 3),
            'arousal': round(float(_TAG_AROUSAL.get(strongest_tag, 0.0)), 3),
            'confidence': 0.85,
            'source': 'lexicon',
        }
    if factual or not use_onnx:
        return None
    try:
        from .text_emotion import get_text_emotion_classifier

        return get_text_emotion_classifier().predict(text)
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


def speech_sentiment(text):
    """Score Vietnamese conversational affect cues. Return None for neutral moves or questions."""
    det = speech_sentiment_details(text, use_onnx=False)
    if det is None:
        return None
    return det['score'], det['tag']


def _recency_average(entries, now, ttl):
    recent = [entry for entry in entries if 0 <= now - entry[0] <= ttl]
    if not recent:
        return None, '', None, 0.0
    total_w = 0.0
    total_s = 0.0
    total_c = 0.0
    arousals = []
    for entry in recent:
        t, score, _tag = entry[0], entry[1], entry[2]
        arousal = entry[3] if len(entry) > 3 else None
        conf = entry[4] if len(entry) > 4 else 0.78
        age = max(0.0, now - t)
        decay = max(0.3, 1.0 - 0.65 * (age / max(1.0, float(ttl))))
        w = decay * max(0.25, min(1.0, float(conf)))
        total_w += w
        # Fade old evidence toward neutral even when this is the only channel.
        strength = min(1.0, (ttl - age) / max(1, ttl - TAG_TTL))
        total_s += w * (50 + (score - 50) * strength)
        total_c += decay * max(0.25, min(1.0, float(conf)))
        if arousal is not None:
            arousals.append((w, float(arousal) * strength))
    mean_conf = max(0.25, min(1.0, total_c / len(recent)))
    mean_arousal = (
        round(clamp(sum(w * a for w, a in arousals) / sum(w for w, _ in arousals), -1.0, 1.0), 3)
        if arousals
        else None
    )
    tag = recent[-1][2] if now - recent[-1][0] <= TAG_TTL else ''
    return round(clamp(total_s / total_w, 0, 100)), tag, mean_arousal, round(mean_conf, 3)


def _weighted_dim(values, base_weights, confs):
    active = {k: v for k, v in values.items() if v is not None}
    if not active:
        return 0.0
    num = sum(base_weights[k] * confs[k] * active[k] for k in active)
    den = sum(base_weights[k] * confs[k] for k in active)
    return round(clamp(num / den, -1.0, 1.0), 3) if den > 0 else 0.0


class MoodWindow(ExpressionWindow):
    """Confidence-weighted 4-channel affect window outputting 2D Valence-Arousal + D'Mello states."""

    def __init__(self):
        super().__init__()
        self.speech_samples = deque(maxlen=20)
        self.prosody_samples = deque(maxlen=20)
        self.behavior_events = deque(maxlen=20)
        self.state_history = deque(maxlen=6)
        self.visual_details = deque(maxlen=40)
        self.visual_time = float('-inf')
        self.last_visual_meta = {
            'backend': 'none',
            'label': 'khong_ro',
            'confidence': 0.0,
            'fatigue': 0.0,
            'focus': 0.0,
        }

    def add(self, label, now):
        if not isfinite(now) or (self.samples and now < self.visual_time):
            return
        self.visual_time = now
        if self.visual_details and now - self.visual_details[-1][0] > 2:
            self.visual_details.clear()
        super().add(label, now)
        self.last_visual_meta['label'] = str(label)

    def add_visual_detail(self, detail, now):
        """Record continuous HSEmotion / MediaPipe blendshape telemetry alongside label."""
        if not isinstance(detail, dict) or not isfinite(now) or (self.samples and now < self.visual_time):
            return
        label = str(detail.get('label', 'khong_ro'))
        try:
            conf, fatigue, focus, valence, arousal = (
                float(detail.get(key, 0.6 if key == 'confidence' else 0.0))
                for key in ('confidence', 'fatigue', 'focus', 'valence', 'arousal')
            )
        except (TypeError, ValueError, OverflowError):
            return
        if not all(map(isfinite, (conf, fatigue, focus, valence, arousal))):
            return
        self.add(label, now)
        conf, fatigue, focus = (clamp(value, 0.0, 1.0) for value in (conf, fatigue, focus))
        self.last_visual_meta = {
            'backend': str(detail.get('backend', self.last_visual_meta['backend'] or 'none')),
            'label': label,
            'confidence': round(conf, 3),
            'fatigue': round(fatigue, 3),
            'focus': round(focus, 3),
        }
        if label not in VISUAL_LABELS or (self.visual_details and now - self.visual_details[-1][0] < 0.5):
            return
        self.visual_details.append(
            (
                float(now),
                clamp(valence, -1.0, 1.0),
                clamp(arousal, -1.0, 1.0),
                max(0.25, conf),
                fatigue,
                focus,
            )
        )

    @staticmethod
    def _signal(samples, score, now, tag, arousal, confidence):
        if arousal is None:
            arousal = _TAG_AROUSAL.get(tag, 0.0)
        try:
            now, score, arousal, confidence = map(float, (now, score, arousal, confidence))
        except (ValueError, TypeError, OverflowError):
            return
        if not all(map(isfinite, (now, score, arousal, confidence))) or (samples and now < samples[-1][0]):
            return
        samples.append((now, clamp(score, 0, 100), str(tag), clamp(arousal, -1, 1), clamp(confidence, 0, 1)))

    def add_speech(self, score, now, tag='', *, arousal=None, confidence=0.82):
        self._signal(self.speech_samples, score, now, tag, arousal, confidence)

    def add_prosody(self, score, now, tag='', *, arousal=None, confidence=0.75):
        self._signal(self.prosody_samples, score, now, tag, arousal, confidence)

    def add_behavior(self, kind, now):
        self.behavior_events.append((float(now), str(kind)))

    def record_state(self, state, now):
        self.state_history.append((float(now), str(state)))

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
        eval_swing=0.0,
    ):
        recent = [(t, label) for t, label in self.samples if 0 <= now - t <= WINDOW]
        valid = [(t, label) for t, label in recent if label in VISUAL_LABELS]
        away_labels = sum(label == 'mat_tap_trung' for _, label in recent)
        unknown_labels = sum(label == 'khong_ro' for _, label in recent)
        counts = Counter(label for _, label in valid)
        n = len(valid)
        if len(recent) < 6 or now - recent[-1][0] > 3.0:
            presence = 'unknown'
        elif (n == 0 and unknown_labels >= 6) or (away_labels >= 6 and n < 3):
            presence = 'absent'
        else:
            presence = 'present'
        span = valid[-1][0] - valid[0][0] if valid else 0
        tail = [label for _, label in valid[-5:]]
        visual_score = None
        visual_valence = None
        visual_arousal = None
        visual_conf = 0.0
        visual_fatigue = 0.0
        visual_focus = 0.0
        visual_hint = 'khong_ro'
        visual_reason = 'no_signal'
        slow = False
        recent_details = [d for d in self.visual_details if 0 <= now - d[0] <= WINDOW]
        if valid and now - valid[-1][0] <= 2:
            if n < 10 or span < 5:
                visual_reason = 'warming'
            elif n < 0.6 * len(recent):
                visual_reason = 'unclear'
            else:
                v_sum = (
                    counts['vui']
                    + 0.5 * counts['ngac_nhien']
                    - 0.65 * counts['lo_lang']
                    - 0.8 * counts['cang_thang']
                    - counts['buon']
                    - 0.45 * counts['met_moi']
                )
                a_sum = (
                    0.45 * counts['vui']
                    + 0.85 * counts['ngac_nhien']
                    + 0.15 * counts['tap_trung']
                    + 0.70 * counts['lo_lang']
                    + 0.75 * counts['cang_thang']
                    - 0.45 * counts['buon']
                    - 0.80 * counts['met_moi']
                    - 0.10 * counts['binh_thuong']
                )
                if recent_details and now - recent_details[-1][0] <= 2.5 and len(recent_details) >= 3:
                    w_sum = sum(d[3] for d in recent_details)
                    visual_valence = round(clamp(sum(d[1] * d[3] for d in recent_details) / w_sum, -1.0, 1.0), 3)
                    visual_arousal = round(clamp(sum(d[2] * d[3] for d in recent_details) / w_sum, -1.0, 1.0), 3)
                    visual_fatigue = round(sum(d[4] for d in recent_details[-6:]) / len(recent_details[-6:]), 3)
                    visual_focus = round(sum(d[5] for d in recent_details[-6:]) / len(recent_details[-6:]), 3)
                    mean_det_conf = w_sum / len(recent_details)
                    visual_score = round(clamp(50.0 + 50.0 * visual_valence, 0, 100))
                else:
                    visual_score = round(clamp(50 + 50 * v_sum / n, 0, 100))
                    visual_valence = round(clamp(v_sum / n, -1.0, 1.0), 3)
                    visual_arousal = round(clamp(a_sum / n, -1.0, 1.0), 3)
                    mean_det_conf = 1.0
                neg_tail = sum(lbl in ('buon', 'cang_thang', 'lo_lang', 'met_moi') for lbl in tail)
                pos_tail = sum(lbl in ('vui', 'ngac_nhien') for lbl in tail)
                neu_tail = sum(lbl in ('binh_thuong', 'tap_trung') for lbl in tail)
                dominant_tail = max(pos_tail, neg_tail, neu_tail) / max(1, len(tail))
                coverage = n / max(1, len(recent))
                visual_conf = round(
                    max(
                        0.25,
                        min(1.0, coverage * min(1.0, span / 8.0) * (0.65 + 0.35 * dominant_tail) * (0.55 + 0.45 * mean_det_conf)),
                    ),
                    3,
                )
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

        speech_score, speech_tag, speech_arousal, speech_conf = _recency_average(
            self.speech_samples, now, SPEECH_TTL
        )
        speech_valence = round(clamp((speech_score - 50.0) / 50.0, -1.0, 1.0), 3) if speech_score is not None else None
        prosody_score, prosody_tag, prosody_arousal, prosody_conf = _recency_average(
            self.prosody_samples, now, PROSODY_TTL
        )
        behaviors = [kind for t, kind in self.behavior_events if 0 <= now - t <= BEHAVIOR_TTL]
        b_counts = Counter(behaviors)
        graded = bool(last_grade and not last_grade.get('excluded'))
        loss_cp = last_grade.get('loss_cp') if graded else None
        ch_elo = (last_grade.get('challenge_elo') or 0) if graded else 0
        mate_swing = bool(last_grade.get('mate_swing')) if last_grade else False
        ratio = thinking / max(4.0, float(baseline_think)) if baseline_think is not None and thinking > 0 else None

        pacing_score = None
        pacing_valence = None
        pacing_arousal = None
        pacing_conf = 0.0
        pacing_tag = 'balanced'
        if behaviors or (baseline_think is not None and thinking > 0) or away_labels >= 6 or abs(eval_swing) >= 200:
            p_score = 50.0
            p_val = 0.0
            p_aro = 0.0
            if ratio is not None and ratio >= 1.4:
                if mate_swing or (loss_cp is not None and loss_cp >= 180) or b_counts['hint'] > 0 or b_counts['undo'] > 0:
                    p_score -= 22.0
                    p_val -= 0.45
                    p_aro += 0.45
                    pacing_tag = 'frustrated'
                elif in_check:
                    # First impasse under check is mild arousal + slight negative valence (confused -> frustrated if persistent).
                    p_score -= 8.0
                    p_val -= 0.18
                    p_aro += 0.35
                elif (loss_cp is not None and loss_cp <= 30) or ch_elo >= 1400:
                    p_score += 20.0
                    p_val += 0.40
                    p_aro += 0.30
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
                p_val -= 0.35
                p_aro -= 0.45
                pacing_tag = 'bored'
            # Leite et al. (2013) Emotivector: sudden game-state expectation shifts.
            if eval_swing <= -250:
                p_score -= 14.0
                p_val -= 0.40
                p_aro += 0.35
            elif eval_swing >= 200:
                p_score += 12.0
                p_val += 0.35
                p_aro += 0.30
            p_score -= min(20.0, 7.0 * b_counts['undo'])
            p_score -= min(15.0, 5.0 * b_counts['hint'])
            p_score -= min(20.0, 10.0 * b_counts['blunder'])
            if b_counts['fast_blunder']:
                p_score -= min(25.0, 15.0 * b_counts['fast_blunder'])
                p_aro -= 0.45
                pacing_tag = 'bored'
            p_score += min(20.0, 12.0 * b_counts['quiz_solved'])
            p_score += min(20.0, 12.0 * b_counts['brilliant'])
            if b_counts['slow_flow']:
                p_score += min(25.0, 18.0 * b_counts['slow_flow'])
                p_val += 0.40
                p_aro += 0.35
                pacing_tag = 'flow'
            if away_labels >= 6 and presence != 'absent':
                p_score -= 15.0
                p_aro -= 0.40
                if pacing_tag == 'balanced':
                    pacing_tag = 'bored'
            if material_diff <= -6.0:
                p_score -= 8.0
                p_val -= 0.20
            elif material_diff >= 5.0:
                p_score += 6.0
                p_val += 0.15
            pacing_score = round(clamp(p_score, 0, 100))
            pacing_valence = round(clamp((pacing_score - 50.0) / 50.0 + 0.3 * p_val, -1.0, 1.0), 3)
            pacing_arousal = round(clamp(p_aro, -1.0, 1.0), 3)
            pacing_conf = round(
                min(
                    1.0,
                    0.55
                    + (0.25 if baseline_think is not None else 0.0)
                    + (0.20 if behaviors or abs(eval_swing) >= 180 else 0.0),
                ),
                3,
            )

        # Pitch and energy describe activation. They cannot tell delight from anger.
        raw_channels = {
            'visual': visual_score,
            'speech': speech_score,
            'pacing': pacing_score,
        }
        confs = {
            'visual': visual_conf,
            'speech': speech_conf,
            'prosody': prosody_conf,
            'pacing': pacing_conf,
        }
        active = {k: v for k, v in raw_channels.items() if v is not None}
        # Confidence-weighted late fusion: noisy low-confidence streams yield smoothly.
        weighted_sum = sum(CHANNEL_WEIGHTS[k] * confs[k] for k in active)
        eff_weights = {
            k: round((CHANNEL_WEIGHTS[k] * confs[k]) / weighted_sum, 3) if k in active and weighted_sum > 0 else 0.0
            for k in CHANNEL_WEIGHTS
        }
        channels = {
            'visual': {
                'score': visual_score,
                'weight': eff_weights['visual'],
                'confidence': visual_conf,
                'valence': visual_valence,
                'arousal': visual_arousal,
                'active': visual_score is not None,
                'detail': visual_hint if visual_score is not None else visual_reason,
            },
            'speech': {
                'score': speech_score,
                'weight': eff_weights['speech'],
                'confidence': speech_conf,
                'valence': speech_valence,
                'arousal': speech_arousal,
                'active': speech_score is not None,
                'detail': speech_tag,
            },
            'prosody': {
                'score': prosody_score,
                'weight': eff_weights['prosody'],
                'confidence': prosody_conf,
                'valence': None,
                'arousal': prosody_arousal,
                'active': prosody_score is not None,
                'detail': prosody_tag,
            },
            'pacing': {
                'score': pacing_score,
                'weight': eff_weights['pacing'],
                'confidence': pacing_conf,
                'valence': pacing_valence,
                'arousal': pacing_arousal,
                'active': pacing_score is not None,
                'detail': pacing_tag,
            },
        }

        val_map = {'visual': visual_valence, 'speech': speech_valence, 'pacing': pacing_valence}
        aro_map = {'visual': visual_arousal, 'speech': speech_arousal, 'prosody': prosody_arousal, 'pacing': pacing_arousal}
        fused_valence = _weighted_dim(val_map, VALENCE_WEIGHTS, confs)
        fused_arousal = _weighted_dim(aro_map, AROUSAL_WEIGHTS, confs)
        if eval_swing >= 200:
            # A positive surprise should not dampen already elevated arousal.
            observed = _weighted_dim({**aro_map, 'pacing': None}, AROUSAL_WEIGHTS, confs)
            fused_arousal = max(observed, fused_arousal)

        affect_state = 'balanced'
        if report and now < report[1]:
            source = 'player'
            reason = 'reported'
            score, hint, affect_state = _REPORT_MAP.get(report[0], (50, 'binh_thuong', 'balanced'))
            fused_valence, fused_arousal = _REPORT_VA.get(report[0], (0.0, 0.0))
        elif not active:
            score, source, hint, reason = None, 'default', 'khong_ro', visual_reason
        elif list(active.keys()) == ['visual']:
            score, source, hint, reason = visual_score, 'camera', visual_hint, visual_reason
        else:
            score = round(sum(CHANNEL_WEIGHTS[k] * confs[k] * active[k] for k in active) / weighted_sum)
            source = 'multimodal' if len(active) >= 2 else next(iter(active))
            hint = 'vui' if score > 60 else 'buon' if score < 40 else 'binh_thuong'
            reason = 'fused' if len(active) >= 2 else ('stable' if hint != 'binh_thuong' else 'balanced')

        if source != 'player':
            def sustained(label):
                return visual_score is not None and tail.count(label) >= 3

            recent_states = [s for _, s in list(self.state_history)[-2:]]
            stuck_repeat = 'confused' in recent_states or 'frustrated' in recent_states
            high_think = (ratio is not None and ratio >= 1.35) or thinking >= 18
            challenging = ch_elo >= 1350 or in_check
            if (
                speech_tag == 'met'
                or sustained('met_moi')
                or visual_fatigue >= 0.45
                or (prosody_tag == 'tram' and pacing_tag != 'flow' and score is not None and score <= 45)
            ):
                affect_state = 'tired'
            elif speech_tag == 'chan' or pacing_tag == 'bored' or (
                away_labels >= 6 and presence != 'absent' and (score is None or score < 55)
            ):
                affect_state = 'bored'
            elif speech_tag == 'cang_thang' and (
                eval_swing <= -250 or mate_swing or (loss_cp is not None and loss_cp >= 180)
            ):
                # A smile can coexist with frustration immediately after a mistake.
                affect_state = 'frustrated'
                hint = 'buon' if score < 40 else 'binh_thuong'
            elif (
                (speech_tag == 'boi_roi' and not stuck_repeat)
                or (
                    high_think
                    and challenging
                    and -0.35 <= fused_valence <= 0.20
                    and fused_arousal >= 0.0
                    and score is not None
                    and score >= 38
                    and (b_counts['blunder'] + b_counts['undo'] + b_counts['hint'] <= 1)
                    and not stuck_repeat
                    and speech_tag != 'cang_thang'
                )
            ):
                # D'Mello & Graesser (2012): productive confusion precedes frustration.
                affect_state = 'confused'
            elif speech_tag == 'lo_lang' or sustained('lo_lang'):
                affect_state = 'anxious'
            elif speech_tag == 'ngac_nhien' or (
                sustained('ngac_nhien') and tail.count('cang_thang') < 2 and tail.count('buon') < 2
            ):
                affect_state = 'surprised'
            elif (
                (score is not None and score < 40)
                or sustained('cang_thang')
                or pacing_tag == 'frustrated'
                or (high_think and challenging and stuck_repeat and fused_valence < 0.0)
            ):
                affect_state = 'frustrated'
            elif speech_tag == 'phan_khich' or (
                fused_valence >= 0.65 and fused_arousal >= 0.65
                and ((visual_score is not None and 'ngac_nhien' in tail) or eval_swing >= 150)
            ):
                affect_state = 'excited'
            elif (score is not None and score >= 60) or (pacing_tag == 'flow' and (score is None or score >= 45)):
                affect_state = 'flow'
            elif sustained('tap_trung') or (visual_focus >= 0.55 and -0.20 <= fused_valence <= 0.25):
                affect_state = 'focused'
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
            'anxious_labels': counts['lo_lang'],
            'tired_labels': counts['met_moi'],
            'focused_labels': counts['tap_trung'],
            'away_labels': away_labels,
            'presence': presence,
            'span_seconds': round(span, 1),
            'thinking_seconds': int(max(0, thinking)),
            'slow_adjustment': slow,
            'emotion_score': score,
            'emotion_source': source,
            'emotion_reason': reason,
            'expression_hint': hint,
            'valence': fused_valence,
            'arousal': fused_arousal,
            'affect_state': affect_state,
            'channels': channels,
            'visual_backend': self.last_visual_meta['backend'],
            'visual_last_label': self.last_visual_meta['label'],
            'visual_last_conf': round(float(self.last_visual_meta['confidence']), 3),
            'visual_fatigue': visual_fatigue,
            'visual_focus': visual_focus,
            'behavior_counts': dict(b_counts),
            'state_trail': [s for _, s in list(self.state_history)[-5:]],
        }


def challenge(scores):
    """Internal item difficulty calibrated for Xiangqi branching (~28% good moves = 1200)."""
    good = sum(scores[0][1] - value <= 60 for _, value in scores)
    ratio = (len(scores) - good + 1) / (good + 1)
    return clamp(round(1200 + 360 * log10(ratio / 2.5)), 850, 1950)


def expected(elo, difficulty):
    return 1 / (1 + 10 ** ((difficulty - elo) / 400))


def quality(loss):
    # Ignore tiny engine disagreements (<=10 cp). Past 200 cp a blunder yields 0.0;
    # losing a full pawn (100 cp) yields ~0.28 so it decreases Elo at 1200.
    return clamp((200 - loss) / 190, 0, 1) ** 2


def k_factor(rated_moves):
    """Experience-decayed K-factor so long-lived player profiles stabilize cleanly."""
    if rated_moves < 6:
        return 160
    if rated_moves < 20:
        return 90
    if rated_moves < 50:
        return 54
    return 32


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
    k = k_factor(count)
    after = clamp(before + clamp(round(k * (actual - predicted)), -100, 100))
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
        delta = 4 * (score - 60)
    elif hint == 'buon':
        delta = -6 * (40 - score)
    if override == 'auto' and source != 'default':
        if affect in ('confused', 'focused', 'surprised'):
            delta = 0
        elif affect == 'bored':
            # Boredom/too-easy must always raise challenge, even when sentiment score < 40.
            delta = max(100, delta)
        elif affect == 'excited':
            delta = min(160, max(80, delta))
        elif affect == 'anxious':
            delta = min(-80, delta)
        elif affect == 'frustrated':
            delta = min(-60, delta)
        elif affect == 'tired':
            delta = min(-120, delta)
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
    elif source in SMOOTHED_SOURCES:
        # Smooth emotional adjustments including calm return toward balanced.
        # A change in sign or a lost signal ('default') never carries wrong-sign handicap.
        last = 0
        if previous and previous['level_source'] in SMOOTHED_SOURCES:
            last = previous['opponent_elo'] - previous['player_elo']
        if last * delta < 0:
            last = 0
        applied = clamp(player + clamp(delta, last - MAX_STEP_DELTA, last + MAX_STEP_DELTA))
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
    try:
        player_elo, rated_moves, solved, games_played, wins, losses, draws = map(
            int, (player_elo, rated_moves, solved, games_played, wins, losses, draws)
        )
    except (TypeError, ValueError, OverflowError):
        return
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
