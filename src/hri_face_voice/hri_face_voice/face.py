from pathlib import Path

import cv2
import numpy as np


UNKNOWN = 'khong_ro'
AWAY = 'mat_tap_trung'
FACE_MODEL = 'face_detection_yunet_2023mar.onnx'
EXPRESSION_MODEL = 'facial_expression_recognition_mobilefacenet_2022july.onnx'
ALIGNMENT_POINTS = np.array(
    [[38.29, 51.70], [73.53, 51.50], [56.03, 71.74], [41.55, 92.37], [70.73, 92.20]],
    dtype=np.float32,
)
EXPRESSION_LABELS = {
    0: 'cang_thang',
    3: 'vui',
    4: 'binh_thuong',
    5: 'buon',
    6: 'ngac_nhien',
}
# Russell Circumplex (Valence, Arousal) anchors for MobileFaceNet 7 classes:
# 0: angry, 1: disgust, 2: fear, 3: happy, 4: neutral, 5: sad, 6: surprise
EXPRESSION_VA = {
    0: (-0.75, 0.75),
    1: (-0.70, 0.30),
    2: (-0.65, 0.65),
    3: (0.85, 0.45),
    4: (0.00, -0.10),
    5: (-0.85, -0.45),
    6: (0.35, 0.85),
}


def head_pose_engaged(face) -> bool:
    """Return False when YuNet landmarks indicate the head is turned strongly away."""
    if face is None or len(face) < 10:
        return True
    rx, _ry, lx, _ly, nx, _ny = (float(v) for v in face[4:10])
    eye_dist = abs(lx - rx)
    if eye_dist < 4.0:
        return True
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

    def observe(self, probabilities):
        if self.ready:
            return
        probs = np.asarray(probabilities, dtype=np.float64)
        total = float(probs.sum())
        if probs.size != 7 or total <= 0.0 or not np.isfinite(probs).all():
            return
        norm = probs / total
        if (norm[4] >= 0.25 or norm[5] >= 0.25) and norm[3] < 0.60:
            self._samples.append(norm)
            if self.ready:
                mean = np.mean(self._samples, axis=0)
                self.sad_bias = float(min(0.25, max(0.0, mean[5] - 0.15)))
                self.angry_bias = float(min(0.20, max(0.0, mean[0] - 0.12)))

    def adjust(self, probabilities):
        probs = np.asarray(probabilities, dtype=np.float64)
        total = float(probs.sum())
        if probs.size != 7 or total <= 0.0 or not np.isfinite(probs).all():
            return probs
        norm = probs / total
        if not self.ready or norm[4] < 0.15:
            return norm
        adjusted = norm.copy()
        sad_shift = min(float(adjusted[5]), self.sad_bias * 0.7)
        angry_shift = min(float(adjusted[0]), self.angry_bias * 0.7)
        adjusted[5] -= sad_shift
        adjusted[0] -= angry_shift
        adjusted[4] += sad_shift + angry_shift
        adj_total = float(adjusted.sum())
        return adjusted / adj_total if adj_total > 0.0 else norm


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
        self.baseline = BaselineCalibrator()
        self.detector = cv2.FaceDetectorYN.create(
            str(model_dir / FACE_MODEL), '', (320, 320), 0.85,
        )
        self.network = cv2.dnn.readNetFromONNX(str(model_dir / EXPRESSION_MODEL))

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
        return {
            'label': label,
            'confidence': round(confidence, 3),
            'valence': self.last_valence,
            'arousal': self.last_arousal,
            'probs': probs,
        }

    def classify_probabilities(self, probabilities):
        return self.classify_probabilities_details(probabilities)['label']

    def classify(self, frame):
        self.nose_y = None
        self.engaged = True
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
            return AWAY

        points = primary[4:14].reshape((5, 2))
        transform, _ = cv2.estimateAffinePartial2D(points, ALIGNMENT_POINTS)
        if transform is None:
            return UNKNOWN

        face = cv2.warpAffine(image, transform, (112, 112))
        blob = cv2.dnn.blobFromImage(face, 1 / 127.5, mean=(127.5,) * 3, swapRB=True)
        self.network.setInput(blob, 'data')
        scores = self.network.forward('label').reshape(-1)
        if scores.size != 7 or not np.isfinite(scores).all():
            return UNKNOWN
        # Zoo's floating point model exports logits.
        probabilities = np.exp(scores - np.max(scores))
        return self.classify_probabilities(probabilities)


class StableExpression:
    def __init__(self):
        self.last = UNKNOWN
        self.count = 0

    def update(self, label):
        self.count = self.count + 1 if label == self.last else 1
        self.last = label
        return label if self.count >= 3 else UNKNOWN
