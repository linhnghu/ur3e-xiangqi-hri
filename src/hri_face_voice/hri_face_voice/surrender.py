from dataclasses import dataclass
from math import hypot
from pathlib import Path
from time import monotonic

import cv2


@dataclass(frozen=True)
class Hand:
    x: float
    y: float
    width: float
    palm_score: float


def distinct_hands(hands):
    distinct = []
    for hand in sorted(hands, key=lambda item: item.palm_score, reverse=True):
        if all(hypot(hand.x - known.x, hand.y - known.y) > max(12, .9 * max(hand.width, known.width))
               for known in distinct):
            distinct.append(hand)
    return distinct


class RaiseHold:
    def __init__(self):
        self.since = None
        self.emitted = False
        self.last_seen = None

    def update(self, raised, now):
        if not raised:
            self.since = None
            if self.last_seen is None or now - self.last_seen >= 0.5:
                self.emitted = False
            return False
        if self.last_seen is not None and now - self.last_seen >= 0.5:
            self.since = None
            self.emitted = False
        self.last_seen = now
        if self.since is None:
            self.since = now
        if not self.emitted and now - self.since >= 1.5:
            self.emitted = True
            return True
        return False


class SurrenderDetector:
    def __init__(self, model: Path):
        if not model.is_file():
            raise RuntimeError('Chạy scripts/setup.bash để cài mô hình cử chỉ')
        try:
            import mediapipe as mp
        except ImportError as exc:
            raise RuntimeError('Chạy scripts/setup.bash để cài MediaPipe') from exc
        self.mp = mp
        self.model = model
        self.recognizer = self.create_recognizer(mp.tasks.vision.RunningMode.VIDEO)
        self.crop_recognizer = None
        self.hold = RaiseHold()
        self.timestamp = 0
        self.two_palms_frames = 0

    def create_recognizer(self, mode):
        vision = self.mp.tasks.vision
        return vision.GestureRecognizer.create_from_options(
            vision.GestureRecognizerOptions(
                base_options=self.mp.tasks.BaseOptions(model_asset_path=str(self.model)),
                running_mode=mode,
                num_hands=2,
                min_hand_detection_confidence=.4,
                min_hand_presence_confidence=.45,
            )
        )

    def recognize(self, frame, recognizer, timestamp=None):
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        image = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb)
        if timestamp is None:
            return recognizer.recognize(image)
        return recognizer.recognize_for_video(image, timestamp)

    @staticmethod
    def candidates(result, frame, left=0):
        height, width = frame.shape[:2]
        hands = []
        for categories, points in zip(result.gestures, result.hand_landmarks):
            score = next((item.score for item in categories if item.category_name == 'Open_Palm'), 0.)
            center = points[9]
            size = hypot((points[5].x - points[17].x) * width, (points[5].y - points[17].y) * height)
            hands.append(Hand(left + center.x * width, center.y * height, size, score))
        return hands

    def two_hand_reading(self, frame, full_frame_hands):
        candidates = full_frame_hands.copy()
        if sum(hand.palm_score >= .45 for hand in candidates) != 2:
            if self.crop_recognizer is None:
                self.crop_recognizer = self.create_recognizer(self.mp.tasks.vision.RunningMode.IMAGE)
            width = frame.shape[1]
            for left, right in ((0, round(.62 * width)), (round(.38 * width), width)):
                crop = frame[:, left:right]
                result = self.recognize(crop, self.crop_recognizer)
                candidates.extend(self.candidates(result, crop, left))
        hands = distinct_hands(candidates)
        # Match machine A's display threshold. Surrender still requires 0.7.
        two_palms = sum(hand.palm_score >= .01 for hand in hands) == 2
        return two_palms, min(len(hands), 2)

    def update(self, frame, nose_y):
        now = monotonic()
        raised = False
        two_palms = False
        hands = 0
        if frame is not None:
            self.timestamp = max(self.timestamp + 1, int(now * 1000))
            result = self.recognize(frame, self.recognizer, self.timestamp)
            full = self.candidates(result, frame)
            two_palms, hands = self.two_hand_reading(frame, full)
            raised = (nose_y is not None and len(result.hand_landmarks) == 1 and len(full) == hands == 1
                      and full[0].palm_score >= .7 and full[0].y / frame.shape[0] < nose_y - .05)
        self.two_palms_frames = self.two_palms_frames + 1 if two_palms else 0
        return self.hold.update(raised, now), self.two_palms_frames >= 2, hands

    def close(self):
        self.recognizer.close()
        if self.crop_recognizer is not None:
            self.crop_recognizer.close()
