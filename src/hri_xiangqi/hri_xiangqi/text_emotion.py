"""Local Vietnamese text emotion classifier backed by INT8 ONNX (no cloud calls)."""

import json
import os
from pathlib import Path
from threading import Lock

import numpy as np

from . import MAX_MESSAGE_CHARS

# Dynamic mapping covering both UIT-VSMEC (7 classes) and GoEmotions (28 classes).
_LABEL_MAP = {
    # UIT-VSMEC 7 classes
    'enjoyment': (82, 'hao_hung', 0.72, 0.50),
    'sadness': (18, 'cang_thang', -0.78, -0.35),
    'anger': (14, 'cang_thang', -0.78, 0.72),
    'fear': (22, 'lo_lang', -0.62, 0.70),
    'disgust': (16, 'cang_thang', -0.72, 0.35),
    'surprise': (64, 'ngac_nhien', 0.25, 0.80),
    # GoEmotions 28 classes
    'excitement': (92, 'phan_khich', 0.88, 0.85),
    'joy': (86, 'hao_hung', 0.82, 0.55),
    'amusement': (84, 'hao_hung', 0.76, 0.55),
    'admiration': (80, 'hao_hung', 0.70, 0.40),
    'pride': (82, 'hao_hung', 0.74, 0.45),
    'love': (85, 'hao_hung', 0.82, 0.45),
    'gratitude': (78, 'tich_cuc', 0.72, 0.25),
    'optimism': (76, 'tich_cuc', 0.68, 0.35),
    'approval': (72, 'tich_cuc', 0.55, 0.20),
    'caring': (74, 'tich_cuc', 0.60, 0.15),
    'relief': (74, 'tich_cuc', 0.62, -0.15),
    'curiosity': (58, 'tich_cuc', 0.20, 0.35),
    'realization': (60, 'ngac_nhien', 0.15, 0.50),
    'confusion': (44, 'boi_roi', -0.15, 0.35),
    'nervousness': (24, 'lo_lang', -0.55, 0.68),
    'embarrassment': (28, 'lo_lang', -0.45, 0.45),
    'annoyance': (24, 'cang_thang', -0.58, 0.55),
    'disapproval': (26, 'cang_thang', -0.50, 0.35),
    'disappointment': (22, 'cang_thang', -0.66, -0.15),
    'remorse': (24, 'cang_thang', -0.60, -0.15),
    'grief': (12, 'cang_thang', -0.90, -0.30),
}
_NEUTRAL_LABELS = frozenset(('other', 'neutral'))
_MIN_CONFIDENCE = 0.48


def _default_model_dir() -> Path:
    env_dir = os.environ.get('HRI_TEXT_EMOTION_DIR', '').strip()
    if env_dir:
        return Path(env_dir).expanduser()
    # Look up workspace/.hri-face-voice/models/text_emotion relative to cwd or package root.
    cwd_candidate = Path.cwd() / '.hri-face-voice/models/text_emotion'
    if cwd_candidate.is_dir():
        return cwd_candidate
    repo_candidate = Path(__file__).resolve().parents[3] / '.hri-face-voice/models/text_emotion'
    return repo_candidate


class TextEmotionClassifier:
    """Lazy CPU INT8 ONNX classifier for Vietnamese conversational emotion."""

    def __init__(self, model_dir: Path | None = None, *, min_confidence: float = _MIN_CONFIDENCE):
        self.model_dir = Path(model_dir) if model_dir is not None else _default_model_dir()
        self.min_confidence = float(min_confidence)
        self._lock = Lock()
        self._loaded = False
        self._session = None
        self._tokenizer = None
        self._id2label = {}
        self._input_names = ()

    @property
    def available(self) -> bool:
        return (
            (self.model_dir / 'model_int8.onnx').is_file()
            and (self.model_dir / 'tokenizer.json').is_file()
            and (self.model_dir / 'config.json').is_file()
        )

    def _ensure_loaded(self) -> bool:
        if self._loaded:
            return self._session is not None
        with self._lock:
            if self._loaded:
                return self._session is not None
            self._loaded = True
            if not self.available:
                return False
            try:
                import onnxruntime as ort
                from tokenizers import Tokenizer

                cfg = json.loads((self.model_dir / 'config.json').read_text(encoding='utf-8'))
                raw_map = cfg.get('id2label') or {}
                self._id2label = {int(k): str(v).strip().lower() for k, v in raw_map.items()}
                tok = Tokenizer.from_file(str(self.model_dir / 'tokenizer.json'))
                tok.enable_truncation(max_length=128)
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 2
                sess = ort.InferenceSession(
                    str(self.model_dir / 'model_int8.onnx'),
                    opts,
                    providers=['CPUExecutionProvider'],
                )
                self._input_names = tuple(i.name for i in sess.get_inputs())
                self._tokenizer = tok
                self._session = sess
                return True
            except (ImportError, OSError, RuntimeError, ValueError, KeyError, TypeError):
                self._session = None
                self._tokenizer = None
                return False

    def predict(self, text: str) -> dict | None:
        if not text or not isinstance(text, str):
            return None
        # Match the game's input budget before tokenizing long ASR transcripts.
        cleaned = text.strip()[:MAX_MESSAGE_CHARS]
        if len(cleaned) < 2 or not any(c.isalpha() for c in cleaned):
            return None
        if not self._ensure_loaded():
            return None
        try:
            enc = self._tokenizer.encode(cleaned)
            feed = {'input_ids': np.array([enc.ids], dtype=np.int64)}
            if 'attention_mask' in self._input_names:
                feed['attention_mask'] = np.array([enc.attention_mask], dtype=np.int64)
            if 'token_type_ids' in self._input_names:
                feed['token_type_ids'] = np.array([enc.type_ids], dtype=np.int64)
            logits = self._session.run(None, feed)[0][0]
            shifted = logits - float(np.max(logits))
            probs = np.exp(shifted)
            probs = probs / float(np.sum(probs))
            idx = int(np.argmax(probs))
            conf = float(probs[idx])
            emotion = self._id2label.get(idx, 'other')
            if emotion in _NEUTRAL_LABELS or conf < self.min_confidence:
                return None
            mapped = _LABEL_MAP.get(emotion)
            if mapped is None:
                return None
            base_score, tag, base_val, base_aro = mapped
            # Pull score slightly toward 50 when confidence is moderate.
            strength = max(0.55, min(1.0, (conf - 0.35) / 0.55))
            score = round(max(5.0, min(95.0, 50.0 + (base_score - 50.0) * strength)))
            valence = round(max(-1.0, min(1.0, base_val * strength)), 3)
            arousal = round(max(-1.0, min(1.0, base_aro * strength)), 3)
            return {
                'score': int(score),
                'tag': tag,
                'valence': valence,
                'arousal': arousal,
                'confidence': round(max(0.40, min(0.95, conf)), 3),
                'emotion': emotion,
                'source': 'onnx',
            }
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return None


_DEFAULT_LOCK = Lock()
_DEFAULT_CLASSIFIER: TextEmotionClassifier | None = None


def get_text_emotion_classifier() -> TextEmotionClassifier:
    global _DEFAULT_CLASSIFIER
    if _DEFAULT_CLASSIFIER is None:
        with _DEFAULT_LOCK:
            if _DEFAULT_CLASSIFIER is None:
                _DEFAULT_CLASSIFIER = TextEmotionClassifier()
    return _DEFAULT_CLASSIFIER
