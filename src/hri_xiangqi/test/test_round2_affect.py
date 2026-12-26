from unittest.mock import Mock

import numpy as np
import pytest

from hri_face_voice.face import (
    UNKNOWN,
    BaselineCalibrator,
    BlendshapeTracker,
    ExpressionClassifier,
    head_pose_engaged,
)
from hri_xiangqi.adaptation import (
    MoodWindow,
    adapt,
    save_profile,
    speech_sentiment_details,
)
from hri_xiangqi.game import candidates


@pytest.mark.parametrize("onnx", [False, True])
@pytest.mark.parametrize(
    "text",
    [
        "Bạn ăn rồi còn gì nữa",
        "Song xe đoạt soái",
        "Tướng xuất cung rồi",
        "Pháo đầu mã đội",
        "Hôm nay trời mát rồi",
        "Phòng này ồn đấy",
        "Để qua bên kia đi",
        "Đá qua bên cánh phải",
        "Con mã của mình bị ăn rồi",
        "Xe của bạn chết rồi nhé",
        "Mây sai rồi kìa",
        "Bắt chết con pháo của bạn",
    ],
)
def test_no_implicit_sentiment(text, onnx):
    assert speech_sentiment_details(text, use_onnx=onnx) is None


@pytest.mark.parametrize("text", ["chan vcl", "ez qua"])
def test_slang(text):
    assert speech_sentiment_details(text)["tag"] == "chan"


def test_eye_mouth():
    tracker = BlendshapeTracker()
    for _ in range(3):
        assert (
            tracker.update({"eyeBlinkLeft": 0.7, "eyeBlinkRight": 0.7})["fatigue"] == 0
        )
    for i in range(20):
        assert tracker.update({"jawOpen": 0.5 if i >= 14 else 0.1})["fatigue"] < 0.45
    for _ in range(12):
        result = tracker.update({"jawOpen": 0.85})
    assert result["fatigue"] >= 0.45
    bad = tracker.update({"mouthSmileLeft": float("nan"), "eyeWideLeft": float("nan")})
    assert tracker.update({"eyeBlinkLeft": None})["fatigue"] == 0
    assert not bad["smile_boost"] and not bad["surprise_boost"]


def test_model_disagreement():
    clf = ExpressionClassifier.__new__(ExpressionClassifier)
    clf.min_confidence = 0.5
    out = clf.classify_ensemble_outputs(
        [0, 0, 0, 0, 8, 0, 0, 0, 0.9, 0.5],
        [0.005, 0.005, 0.005, 0.005, 0.005, 0.97, 0.005],
    )
    assert out["label"] == UNKNOWN and out["confidence"] < 0.5


@pytest.mark.parametrize("shape", [(0, 0, 3), (240, 320), (240, 320, 4), (24, 25, 1)])
def test_missing_frame(shape):
    clf = ExpressionClassifier.__new__(ExpressionClassifier)
    clf.detector = Mock()
    clf.detector.detect.return_value = None, None
    clf.backend = "ensemble"
    clf.last_detail = {"label": "vui"}
    assert clf.classify(np.zeros(shape, dtype=np.uint8)) == UNKNOWN
    assert clf.last_detail["label"] == UNKNOWN


def test_baseline_and_head():
    baseline = BaselineCalibrator()
    for _ in range(20):
        baseline.observe([0.02, 0.01, 0.02, 0.02, 0.05, 0.86, 0.02])
    assert not baseline.ready
    assert not head_pose_engaged([100, 100, 80, 80, 140, 120, 142, 120, 170, 140])


def test_invalid_samples(tmp_path):
    w = MoodWindow()
    w.add_visual_detail({"label": "binh_thuong", "confidence": float("nan")}, 10)
    assert not w.samples and w.observe(11, 5)["emotion_score"] is None
    for method in (w.add_speech, w.add_prosody):
        method(60, 12)
        method(50, 10)
        method(float("nan"), 13)
    assert len(w.speech_samples) == len(w.prosody_samples) == 1
    w.add_visual_detail({"label": "vui"}, 12)
    w.add_visual_detail({"label": "buon"}, 10)
    assert w.last_visual_meta["label"] == "vui"
    profile = tmp_path / "profile.json"
    save_profile(profile, player_elo=float("nan"))
    assert not profile.exists()
    assert candidates([("A1A2", -90000)], 1200) == ["A1A2"]


def test_preserve_manual_level_and_expiry():
    w = MoodWindow()
    assert (
        adapt(w.observe(10, 1), {"player_elo": 2200, "rated_moves": 12}, "easy")[
            "opponent_elo"
        ]
        == 900
    )
    assert w.observe(10, 1, ("buon", 30))["emotion_score"] == 0
    assert w.observe(31, 1, ("buon", 30))["emotion_score"] is None
    w.add_speech(70, 10)
    assert w.observe(101, 1)["emotion_score"] is None


def test_onnx_input_budget():
    from hri_xiangqi.text_emotion import TextEmotionClassifier

    clf = TextEmotionClassifier()
    clf._ensure_loaded = Mock(return_value=True)
    assert clf.predict("??!!!...") is None
    clf._ensure_loaded.assert_not_called()
    clf._tokenizer = Mock()
    clf._tokenizer.encode.side_effect = ValueError()
    assert clf.predict("x" * 1000) is None
    clf._tokenizer.encode.assert_called_once_with("x" * 300)
