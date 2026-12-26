from pathlib import Path

import cv2
import numpy as np


UNKNOWN = 'khong_ro'
AWAY = 'mat_tap_trung'
FACE_MODEL = 'face_detection_yunet_2023mar.onnx'
EXPRESSION_MODEL = 'facial_expression_recognition_mobilefacenet_2022july.onnx'
HSEMOTION_MODEL = 'enet_b0_8_va_mtl.onnx'
FACE_LANDMARKER_MODEL = 'face_landmarker.task'
ALIGNMENT_POINTS = np.array(
    [[38.29, 51.70], [73.53, 51.50], [56.03, 71.74], [41.55, 92.37], [70.73, 92.20]],
    dtype=np.float32,
)
# MobileFaceNet 7-class mapping: 0:angry, 1:disgust, 2:fear, 3:happy, 4:neutral, 5:sad, 6:surprise
EXPRESSION_LABELS = {
    0: 'cang_thang',
    3: 'vui',
    4: 'binh_thuong',
    5: 'buon',
    6: 'ngac_nhien',
}
# Russell Circumplex (Valence, Arousal) anchors for MobileFaceNet 7 classes:
EXPRESSION_VA = {
    0: (-0.75, 0.75),
    1: (-0.70, 0.30),
    2: (-0.65, 0.65),
    3: (0.85, 0.45),
    4: (0.00, -0.10),
    5: (-0.85, -0.45),
    6: (0.35, 0.85),
}
# HSEmotion (AffectNet 8-class alphabetical order):
# 0:Anger, 1:Contempt, 2:Disgust, 3:Fear, 4:Happiness, 5:Neutral, 6:Sadness, 7:Surprise
HSEMOTION_LABELS = {
    0: 'cang_thang',
    1: 'cang_thang',
    2: 'cang_thang',
    3: 'lo_lang',
    4: 'vui',
    5: 'binh_thuong',
    6: 'buon',
    7: 'ngac_nhien',
}
HSEMOTION_VA = {
    0: (-0.75, 0.75),
    1: (-0.50, 0.25),
    2: (-0.70, 0.30),
    3: (-0.65, 0.70),
    4: (0.85, 0.50),
    5: (0.00, -0.10),
    6: (-0.85, -0.45),
    7: (0.35, 0.85),
}
_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def head_pose_engaged(face) -> bool:
    """Return False when YuNet landmarks indicate the head is turned strongly away."""
    if face is None or len(face) < 10:
        return True
    rx, _ry, lx, _ly, nx, _ny = (float(v) for v in face[4:10])
    eye_dist = abs(lx - rx)
    if eye_dist < 4.0:
        # A tiny face has no reliable yaw. A large one can still be in profile.
        return face[2] < 24 or abs(nx - (rx + lx) / 2) <= face[2] * 0.2
    eye_mid_x = 0.5 * (rx + lx)
    yaw_ratio = abs(nx - eye_mid_x) / eye_dist
    return yaw_ratio <= 0.65


class BaselineCalibrator:
    """Learn per-user resting-face bias toward sad/angry over the first ~18 frames."""

    def __init__(self, target_frames: int = 18):
        self.target_frames = max(1, int(target_frames))
        self._samples = []
        self.sad_bias = 0.0
        self.angry_bias = 0.0

    @property
    def ready(self) -> bool:
        return len(self._samples) >= self.target_frames

    def observe(self, probabilities, *, neutral_idx=4, sad_idx=5, happy_idx=3, angry_idx=0):
        if self.ready:
            return
        probs = np.asarray(probabilities, dtype=np.float64)
        total = float(probs.sum())
        if probs.size < 7 or total <= 0.0 or not np.isfinite(probs).all():
            return
        norm = probs / total
        if norm[neutral_idx] >= 0.35 and norm[neutral_idx] >= max(norm[sad_idx], norm[happy_idx], norm[angry_idx]):
            self._samples.append((norm[neutral_idx], norm[sad_idx], norm[angry_idx]))
            if self.ready:
                mean = np.mean(self._samples, axis=0)
                self.sad_bias = float(min(0.25, max(0.0, mean[1] - 0.15)))
                self.angry_bias = float(min(0.20, max(0.0, mean[2] - 0.12)))

    def adjust(self, probabilities, *, neutral_idx=4, sad_idx=5, angry_idx=0):
        probs = np.asarray(probabilities, dtype=np.float64)
        total = float(probs.sum())
        if probs.size < 7 or total <= 0.0 or not np.isfinite(probs).all():
            return probs
        norm = probs / total
        if not self.ready or norm[neutral_idx] < 0.15:
            return norm
        adjusted = norm.copy()
        sad_shift = min(float(adjusted[sad_idx]), self.sad_bias * 0.7)
        angry_shift = min(float(adjusted[angry_idx]), self.angry_bias * 0.7)
        adjusted[sad_idx] -= sad_shift
        adjusted[angry_idx] -= angry_shift
        adjusted[neutral_idx] += sad_shift + angry_shift
        adj_total = float(adjusted.sum())
        return adjusted / adj_total if adj_total > 0.0 else norm


class BlendshapeTracker:
    """Rolling ~20-frame MediaPipe ARKit blendshape tracker for fatigue and chess focus."""

    def __init__(self, window: int = 20):
        self.window = max(3, int(window))
        self._blinks = []
        self._yawns = []
        self._focus = []

    def update(self, blendshapes) -> dict:
        if not blendshapes:
            return {'fatigue': 0.0, 'focus': 0.0, 'smile_boost': 0.0, 'surprise_boost': 0.0}
        try:
            if isinstance(blendshapes, dict):
                scores = {str(k): float(v) for k, v in blendshapes.items()}
            else:
                scores = {str(getattr(c, 'category_name', '')): float(getattr(c, 'score', 0.0)) for c in blendshapes}
        except (TypeError, ValueError, OverflowError):
            return self.update(None)
        if not all(np.isfinite(v) for v in scores.values()):
            return self.update(None)
        blink = min(scores.get('eyeBlinkLeft', 0.0), scores.get('eyeBlinkRight', 0.0))
        jaw_open = scores.get('jawOpen', 0.0)
        brow_down = 0.5 * (scores.get('browDownLeft', 0.0) + scores.get('browDownRight', 0.0))
        brow_up = scores.get('browInnerUp', 0.0)
        eye_wide = 0.5 * (scores.get('eyeWideLeft', 0.0) + scores.get('eyeWideRight', 0.0))
        smile = 0.5 * (scores.get('mouthSmileLeft', 0.0) + scores.get('mouthSmileRight', 0.0))
        frown = 0.5 * (scores.get('mouthFrownLeft', 0.0) + scores.get('mouthFrownRight', 0.0))

        self._blinks.append(1.0 if blink > 0.55 else 0.0)
        self._yawns.append(1.0 if jaw_open >= 0.65 and smile < 0.35 else 0.0)
        focused_frame = 1.0 if (0.18 <= brow_down <= 0.65 and smile < 0.30 and frown < 0.35) else 0.0
        self._focus.append(focused_frame)
        if len(self._blinks) > self.window:
            self._blinks = self._blinks[-self.window :]
            self._yawns = self._yawns[-self.window :]
            self._focus = self._focus[-self.window :]

        perclos = float(sum(self._blinks) / max(1, len(self._blinks)))
        # Isolated mouth openings during speech do not make a sustained yawn.
        sustained = all(self._yawns[-min(8, self.window):])
        yawn_rate = sum(self._yawns) / self.window if sustained else 0.0
        fatigue = 0.0
        if len(self._blinks) == self.window:
            fatigue = min(1.0, perclos * 0.85 + min(1.0, yawn_rate * 2.5) * 0.65)
        focus = float(sum(self._focus) / max(1, len(self._focus)))
        return {
            'fatigue': round(fatigue, 3),
            'focus': round(focus, 3),
            'smile_boost': round(max(0.0, min(1.0, smile)), 3),
            'surprise_boost': round(max(0.0, min(1.0, 0.55 * eye_wide + 0.45 * brow_up)), 3),
        }


def select_primary_face(faces, width: int, height: int):
    """Pick the foreground player when spectators also appear in the camera view."""
    if faces is None or len(faces) == 0:
        return None
    if len(faces) == 1:
        return faces[0]
    cx0, cy0 = width * 0.5, height * 0.5
    norm_w, norm_h = max(1.0, float(width)), max(1.0, float(height))
    areas = [max(0.0, float(f[2])) * max(0.0, float(f[3])) for f in faces]
    biggest = max(areas, default=0.0)
    if biggest <= 0.0:
        return None
    best_face = None
    best_score = -1.0
    for row, area in zip(faces, areas):
        if area < 0.18 * biggest:
            continue
        cx = float(row[0]) + 0.5 * float(row[2])
        cy = float(row[1]) + 0.5 * float(row[3])
        dx = (cx - cx0) / norm_w
        dy = (cy - cy0) / norm_h
        proximity = 1.0 / (1.0 + 1.5 * (dx * dx + dy * dy))
        score = area * proximity
        if score > best_score:
            best_score = score
            best_face = row
    return best_face


class ExpressionClassifier:
    def __init__(self, model_dir: Path, min_confidence: float):
        self.min_confidence = min_confidence
        self.nose_y = None
        self.engaged = True
        self.last_confidence = 0.0
        self.last_valence = 0.0
        self.last_arousal = 0.0
        self.last_detail = {
            'label': UNKNOWN,
            'confidence': 0.0,
            'valence': 0.0,
            'arousal': 0.0,
            'fatigue': 0.0,
            'focus': 0.0,
            'backend': 'none',
        }
        self.baseline = BaselineCalibrator()
        self.blendshapes = BlendshapeTracker()
        self.detector = cv2.FaceDetectorYN.create(
            str(model_dir / FACE_MODEL), '', (320, 320), 0.85,
        )
        self.hsemotion = None
        self.hsemotion_input = ''
        self.network = None
        self.landmarker = None
        self.backend = 'mobilefacenet'

        hse_path = model_dir / HSEMOTION_MODEL
        if hse_path.is_file():
            try:
                import onnxruntime as ort

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 2
                self.hsemotion = ort.InferenceSession(str(hse_path), opts, providers=['CPUExecutionProvider'])
                self.hsemotion_input = self.hsemotion.get_inputs()[0].name
                self.backend = 'hsemotion'
            except (ImportError, OSError, RuntimeError, ValueError):
                self.hsemotion = None
        mfn_path = model_dir / EXPRESSION_MODEL
        if mfn_path.is_file():
            self.network = cv2.dnn.readNetFromONNX(str(mfn_path))
            if self.hsemotion is not None:
                self.backend = 'ensemble'
            else:
                self.backend = 'mobilefacenet'

        landmarker_path = model_dir / FACE_LANDMARKER_MODEL
        if landmarker_path.is_file():
            try:
                from mediapipe.tasks import python as mp_py
                from mediapipe.tasks.python import vision as mp_vision

                opts = mp_vision.FaceLandmarkerOptions(
                    base_options=mp_py.BaseOptions(model_asset_path=str(landmarker_path)),
                    running_mode=mp_vision.RunningMode.IMAGE,
                    output_face_blendshapes=True,
                    num_faces=1,
                )
                self.landmarker = mp_vision.FaceLandmarker.create_from_options(opts)
            except Exception:
                self.landmarker = None

    def classify_hsemotion_outputs(self, raw_output, blendshapes=None):
        """Parse 10-dim HSEmotion output (8 emotion logits + valence + arousal) + blendshapes."""
        arr = np.asarray(raw_output, dtype=np.float64).reshape(-1)
        if arr.size < 8 or not np.isfinite(arr[:8]).all():
            self.last_confidence = 0.0
            self.last_valence = 0.0
            self.last_arousal = 0.0
            self.last_detail = {
                'label': UNKNOWN,
                'confidence': 0.0,
                'valence': 0.0,
                'arousal': 0.0,
                'fatigue': 0.0,
                'focus': 0.0,
                'backend': 'hsemotion',
            }
            return self.last_detail
        logits = arr[:8]
        probs = np.exp(logits - np.max(logits))
        probs = probs / float(probs.sum())
        baseline = getattr(self, 'baseline', None)
        if baseline is not None:
            baseline.observe(probs, neutral_idx=5, sad_idx=6, happy_idx=4, angry_idx=0)
            probs = baseline.adjust(probs, neutral_idx=5, sad_idx=6, angry_idx=0)

        va_val = float(sum(probs[i] * HSEMOTION_VA[i][0] for i in range(8)))
        va_aro = float(sum(probs[i] * HSEMOTION_VA[i][1] for i in range(8)))
        if arr.size >= 10 and np.isfinite(arr[8]) and np.isfinite(arr[9]) and -1.5 <= arr[8] <= 1.5 and -1.5 <= arr[9] <= 1.5:
            valence = 0.72 * max(-1.0, min(1.0, float(arr[8]))) + 0.28 * va_val
            arousal = 0.72 * max(-1.0, min(1.0, float(arr[9]))) + 0.28 * va_aro
        else:
            valence, arousal = va_val, va_aro

        bs_tracker = getattr(self, 'blendshapes', None)
        bs = bs_tracker.update(blendshapes) if (bs_tracker is not None and blendshapes is not None) else {
            'fatigue': 0.0,
            'focus': 0.0,
            'smile_boost': 0.0,
            'surprise_boost': 0.0,
        }
        winner = int(np.argmax(probs))
        confidence = float(probs[winner])
        if bs['fatigue'] >= 0.45:
            label = 'met_moi'
            valence = min(valence, -0.35)
            arousal = min(arousal, -0.70)
            confidence = max(confidence, bs['fatigue'])
        elif winner in (5, 6, 0) and bs['focus'] >= 0.55 and probs[5] >= 0.25 and (probs[5] + probs[6] + probs[0]) >= 0.60:
            label = 'tap_trung'
            valence = max(-0.20, min(0.20, valence))
            confidence = max(confidence, bs['focus'])
        elif confidence < self.min_confidence:
            label = UNKNOWN
        elif winner == 6 and probs[5] >= 0.30 and (probs[6] - probs[5]) < 0.09:
            label = 'binh_thuong'
        elif winner == 0 and probs[5] >= 0.28 and (probs[0] - probs[5]) < 0.10:
            label = 'binh_thuong'
        else:
            label = HSEMOTION_LABELS.get(winner, UNKNOWN)

        self.last_confidence = round(confidence, 3)
        self.last_valence = round(max(-1.0, min(1.0, valence)), 3)
        self.last_arousal = round(max(-1.0, min(1.0, arousal)), 3)
        self.last_detail = {
            'label': label,
            'confidence': self.last_confidence,
            'valence': self.last_valence,
            'arousal': self.last_arousal,
            'fatigue': bs['fatigue'],
            'focus': bs['focus'],
            'backend': 'hsemotion',
            'probs': probs,
        }
        return self.last_detail

    def classify_probabilities_details(self, probabilities):
        probs = np.asarray(probabilities, dtype=np.float64)
        total = float(probs.sum())
        if probs.size != 7 or total <= 0.0 or not np.isfinite(probs).all():
            self.last_confidence = 0.0
            self.last_valence = 0.0
            self.last_arousal = 0.0
            return {
                'label': UNKNOWN,
                'confidence': 0.0,
                'valence': 0.0,
                'arousal': 0.0,
                'probs': np.zeros(7, dtype=np.float64),
            }
        probs = probs / total
        baseline = getattr(self, 'baseline', None)
        if baseline is not None:
            baseline.observe(probs)
            probs = baseline.adjust(probs)
        valence = float(sum(probs[i] * EXPRESSION_VA[i][0] for i in range(7)))
        arousal = float(sum(probs[i] * EXPRESSION_VA[i][1] for i in range(7)))
        winner = int(np.argmax(probs))
        confidence = float(probs[winner])
        self.last_confidence = confidence
        self.last_valence = round(max(-1.0, min(1.0, valence)), 3)
        self.last_arousal = round(max(-1.0, min(1.0, arousal)), 3)
        if confidence < self.min_confidence:
            label = UNKNOWN
        # Avoid mistaking a focused, slightly downward chess gaze for sadness
        # when neutral probability is nearly tied with sad.
        elif winner == 5 and probs[4] >= 0.32 and (probs[5] - probs[4]) < 0.08:
            label = 'binh_thuong'
        # Avoid mistaking furrowed concentration brows for tension/anger.
        elif winner == 0 and probs[4] >= 0.30 and (probs[0] - probs[4]) < 0.10:
            label = 'binh_thuong'
        else:
            label = EXPRESSION_LABELS.get(winner, UNKNOWN)
        self.last_detail = {
            'label': label,
            'confidence': round(confidence, 3),
            'valence': self.last_valence,
            'arousal': self.last_arousal,
            'fatigue': 0.0,
            'focus': 0.0,
            'backend': 'mobilefacenet',
        }
        return {
            'label': label,
            'confidence': round(confidence, 3),
            'valence': self.last_valence,
            'arousal': self.last_arousal,
            'probs': probs,
        }

    def classify_probabilities(self, probabilities):
        return self.classify_probabilities_details(probabilities)['label']

    def _extract_blendshapes(self, frame):
        if self.landmarker is None:
            return None
        try:
            import mediapipe as mp

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            res = self.landmarker.detect(mp_img)
            if res.face_blendshapes:
                return res.face_blendshapes[0]
        except Exception:
            return None
        return None

    def _crop_square_face(self, frame, primary, scale):
        h, w = frame.shape[:2]
        x, y, bw, bh = (float(v) / scale for v in primary[:4])
        side = max(bw, bh) * 1.25
        cx, cy = x + 0.5 * bw, y + 0.5 * bh
        x0 = max(0, int(round(cx - 0.5 * side)))
        y0 = max(0, int(round(cy - 0.5 * side)))
        x1 = min(w, int(round(cx + 0.5 * side)))
        y1 = min(h, int(round(cy + 0.5 * side)))
        if x1 - x0 < 16 or y1 - y0 < 16:
            return None
        return frame[y0:y1, x0:x1]

    def _preprocess_hsemotion(self, bgr_crop):
        rgb = cv2.cvtColor(cv2.resize(bgr_crop, (224, 224), interpolation=cv2.INTER_CUBIC), cv2.COLOR_BGR2RGB)
        arr = (rgb.astype(np.float32) / 255.0 - _IMAGENET_MEAN) / _IMAGENET_STD
        return np.transpose(arr, (2, 0, 1))[np.newaxis, ...]

    def _mfn_probabilities(self, aligned_112):
        if self.network is None or aligned_112 is None:
            return None
        blob = cv2.dnn.blobFromImage(aligned_112, 1 / 127.5, mean=(127.5,) * 3, swapRB=True)
        self.network.setInput(blob, 'data')
        scores = self.network.forward('label').reshape(-1)
        if scores.size != 7 or not np.isfinite(scores).all():
            return None
        probs = np.exp(scores - np.max(scores))
        return probs / float(probs.sum())

    def classify_ensemble_outputs(self, hse_raw, mfn_probs, blendshapes=None):
        """50/50 ensemble of HSEmotion (8-cls + VA) and MobileFaceNet (7-cls) in shared 6-cls space."""
        arr = np.asarray(hse_raw, dtype=np.float64).reshape(-1)
        mp = np.asarray(mfn_probs, dtype=np.float64).reshape(-1)
        if arr.size < 8 or mp.size != 7 or not np.isfinite(arr[:8]).all() or not np.isfinite(mp).all():
            return self.classify_hsemotion_outputs(hse_raw, blendshapes)
        hp = np.exp(arr[:8] - np.max(arr[:8]))
        hp = hp / float(hp.sum())
        mp = mp / max(1e-12, float(mp.sum()))
        # Shared 6-class order: 0:cang_thang, 1:lo_lang, 2:vui, 3:binh_thuong, 4:buon, 5:ngac_nhien
        h6 = np.array([hp[0] + hp[1] + hp[2], hp[3], hp[4], hp[5], hp[6], hp[7]], dtype=np.float64)
        m6 = np.array([mp[0] + mp[1], mp[2], mp[3], mp[4], mp[5], mp[6]], dtype=np.float64)
        ens = 0.5 * h6 + 0.5 * m6
        baseline = getattr(self, 'baseline', None)
        if baseline is not None:
            # Map 6-class + dummy contempt slot into 7-slot calibrator interface:
            # 0:angry, 1:dummy, 2:fear, 3:happy, 4:neutral, 5:sad, 6:surprise
            tmp7 = np.array([ens[0], 0.0, ens[1], ens[2], ens[3], ens[4], ens[5]], dtype=np.float64)
            baseline.observe(tmp7, neutral_idx=4, sad_idx=5, happy_idx=3, angry_idx=0)
            tmp7 = baseline.adjust(tmp7, neutral_idx=4, sad_idx=5, angry_idx=0)
            ens = np.array([tmp7[0], tmp7[2], tmp7[3], tmp7[4], tmp7[5], tmp7[6]], dtype=np.float64)
        h_va_val = float(sum(hp[i] * HSEMOTION_VA[i][0] for i in range(8)))
        h_va_aro = float(sum(hp[i] * HSEMOTION_VA[i][1] for i in range(8)))
        if arr.size >= 10 and np.isfinite(arr[8]) and np.isfinite(arr[9]) and -1.5 <= arr[8] <= 1.5 and -1.5 <= arr[9] <= 1.5:
            vh = 0.72 * max(-1.0, min(1.0, float(arr[8]))) + 0.28 * h_va_val
            ah = 0.72 * max(-1.0, min(1.0, float(arr[9]))) + 0.28 * h_va_aro
        else:
            vh, ah = h_va_val, h_va_aro
        vm = float(sum(mp[i] * EXPRESSION_VA[i][0] for i in range(7)))
        am = float(sum(mp[i] * EXPRESSION_VA[i][1] for i in range(7)))
        valence = 0.55 * vh + 0.45 * vm
        arousal = 0.55 * ah + 0.45 * am
        bs_tracker = getattr(self, 'blendshapes', None)
        bs = bs_tracker.update(blendshapes) if (bs_tracker is not None and blendshapes is not None) else {
            'fatigue': 0.0,
            'focus': 0.0,
            'smile_boost': 0.0,
            'surprise_boost': 0.0,
        }
        names6 = ('cang_thang', 'lo_lang', 'vui', 'binh_thuong', 'buon', 'ngac_nhien')
        winner = int(np.argmax(ens))
        confidence = float(ens[winner])
        margin = confidence - float(np.partition(ens, -2)[-2])
        if np.argmax(h6) != np.argmax(m6) and margin < 0.10:
            label = UNKNOWN
            confidence = valence = arousal = 0.0
        elif bs['fatigue'] >= 0.45:
            label = 'met_moi'
            valence = min(valence, -0.35)
            arousal = min(arousal, -0.70)
            confidence = max(confidence, bs['fatigue'])
        elif winner in (0, 3, 4) and bs['focus'] >= 0.55 and ens[3] >= 0.25 and (ens[0] + ens[3] + ens[4]) >= 0.60:
            label = 'tap_trung'
            valence = max(-0.20, min(0.20, valence))
            confidence = max(confidence, bs['focus'])
        elif confidence < self.min_confidence:
            label = UNKNOWN
        elif winner == 4 and ens[3] >= 0.30 and (ens[4] - ens[3]) < 0.09:
            label = 'binh_thuong'
        elif winner == 0 and ens[3] >= 0.28 and (ens[0] - ens[3]) < 0.10:
            label = 'binh_thuong'
        else:
            label = names6[winner]
        self.last_confidence = round(confidence, 3)
        self.last_valence = round(max(-1.0, min(1.0, valence)), 3)
        self.last_arousal = round(max(-1.0, min(1.0, arousal)), 3)
        self.last_detail = {
            'label': label,
            'confidence': self.last_confidence,
            'valence': self.last_valence,
            'arousal': self.last_arousal,
            'fatigue': bs['fatigue'],
            'focus': bs['focus'],
            'backend': 'ensemble',
            'probs': ens,
        }
        return self.last_detail

    def classify(self, frame):
        self.nose_y = None
        self.engaged = True
        self.last_detail = dict(label=UNKNOWN, confidence=0.0, valence=0.0, arousal=0.0,
                                fatigue=0.0, focus=0.0, backend=self.backend)
        if (not isinstance(frame, np.ndarray) or not frame.size or frame.dtype != np.uint8
                or frame.ndim != 3 or frame.shape[2] != 3):
            return UNKNOWN
        height, width = frame.shape[:2]
        scale = min(320 / width, 320 / height)
        resized = cv2.resize(frame, (max(1, round(width * scale)), max(1, round(height * scale))))
        image = np.zeros((320, 320, 3), dtype=np.uint8)
        image[:resized.shape[0], :resized.shape[1]] = resized
        _, faces = self.detector.detect(image)
        primary = select_primary_face(faces, resized.shape[1], resized.shape[0])
        if primary is None:
            return UNKNOWN
        self.nose_y = float(primary[9]) / resized.shape[0]
        self.engaged = head_pose_engaged(primary)
        if not self.engaged:
            self.last_detail = {
                'label': AWAY,
                'confidence': 0.0,
                'valence': 0.0,
                'arousal': 0.0,
                'fatigue': 0.0,
                'focus': 0.0,
                'backend': self.backend,
            }
            return AWAY

        if self.hsemotion is not None:
            crop = self._crop_square_face(frame, primary, scale)
            if crop is None:
                return UNKNOWN
            blob = self._preprocess_hsemotion(crop)
            raw = self.hsemotion.run(None, {self.hsemotion_input: blob})[0][0]
            bs = self._extract_blendshapes(frame)
            if self.network is not None:
                points = primary[4:14].reshape((5, 2))
                transform, _ = cv2.estimateAffinePartial2D(points, ALIGNMENT_POINTS)
                if transform is not None:
                    aligned = cv2.warpAffine(image, transform, (112, 112))
                    mfn_probs = self._mfn_probabilities(aligned)
                    if mfn_probs is not None:
                        return self.classify_ensemble_outputs(raw, mfn_probs, bs)['label']
            return self.classify_hsemotion_outputs(raw, bs)['label']

        points = primary[4:14].reshape((5, 2))
        transform, _ = cv2.estimateAffinePartial2D(points, ALIGNMENT_POINTS)
        if transform is None:
            return UNKNOWN

        face = cv2.warpAffine(image, transform, (112, 112))
        mfn_probs = self._mfn_probabilities(face)
        if mfn_probs is None:
            return UNKNOWN
        return self.classify_probabilities(mfn_probs)

    def close(self):
        if self.landmarker is not None:
            try:
                self.landmarker.close()
            except Exception:
                pass
            self.landmarker = None


class StableExpression:
    def __init__(self):
        self.last = UNKNOWN
        self.count = 0

    def update(self, label):
        self.count = self.count + 1 if label == self.last else 1
        self.last = label
        return label if self.count >= 3 else UNKNOWN
