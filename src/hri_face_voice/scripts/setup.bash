#!/usr/bin/env bash
set -eo pipefail

workspace="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)"
runtime="$workspace/.hri-face-voice"
cd "$workspace"
source /opt/ros/humble/setup.bash
export PYTHONNOUSERSITE=1

/usr/bin/python3 -m venv --system-site-packages "$runtime/venv"
"$runtime/venv/bin/python" -m pip uninstall -y opencv-python-headless
"$runtime/venv/bin/python" -m pip install 'numpy<2' 'opencv-contrib-python==4.11.0.86' \
    'faster-whisper==1.2.1' 'mediapipe==0.10.21'

mkdir -p "$runtime/models"
download_model() {
    local model_path="$1" checksum="$2" file
    file="$runtime/models/${model_path##*/}"
    if [[ -f "$file" ]] && printf '%s  %s\n' "$checksum" "$file" | sha256sum --check --status; then
        return
    fi
    curl --fail --silent --show-error --location --retry 2 \
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/$model_path" \
        --output "$file.part"
    printf '%s  %s\n' "$checksum" "$file.part" | sha256sum --check
    mv "$file.part" "$file"
}
download_model face_detection_yunet/face_detection_yunet_2023mar.onnx \
    8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4
download_model facial_expression_recognition/facial_expression_recognition_mobilefacenet_2022july.onnx \
    4f61307602fc089ce20488a31d4e4614e3c9753a7d6c41578c854858b183e1a9

gesture="$runtime/models/gesture_recognizer.task"
gesture_sha=97952348cf6a6a4915c2ea1496b4b37ebabc50cbbf80571435643c455f2b0482
if [[ ! -f "$gesture" ]] || ! printf '%s  %s\n' "$gesture_sha" "$gesture" | sha256sum --check --status; then
    curl -fsSL --retry 2 \
        https://storage.googleapis.com/mediapipe-models/gesture_recognizer/gesture_recognizer/float16/1/gesture_recognizer.task \
        -o "$gesture.part"
    printf '%s  %s\n' "$gesture_sha" "$gesture.part" | sha256sum --check
    mv "$gesture.part" "$gesture"
fi

hsemotion="$runtime/models/enet_b0_8_va_mtl.onnx"
hsemotion_sha=c43e056ad388d4a8dc911832b8291435b2af537f967e5870ebd731574ec7e812
if [[ ! -f "$hsemotion" ]] || ! printf '%s  %s\n' "$hsemotion_sha" "$hsemotion" | sha256sum --check --status; then
    curl -fsSL --retry 2 \
        https://github.com/HSE-asavchenko/face-emotion-recognition/raw/main/models/affectnet_emotions/onnx/enet_b0_8_va_mtl.onnx \
        -o "$hsemotion.part"
    printf '%s  %s\n' "$hsemotion_sha" "$hsemotion.part" | sha256sum --check
    mv "$hsemotion.part" "$hsemotion"
fi

landmarker="$runtime/models/face_landmarker.task"
landmarker_sha=64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff
if [[ ! -f "$landmarker" ]] || ! printf '%s  %s\n' "$landmarker_sha" "$landmarker" | sha256sum --check --status; then
    curl -fsSL --retry 2 \
        https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task \
        -o "$landmarker.part"
    printf '%s  %s\n' "$landmarker_sha" "$landmarker.part" | sha256sum --check
    mv "$landmarker.part" "$landmarker"
fi

HF_HUB_DISABLE_XET=1 "$runtime/venv/bin/python" - "$runtime/models/faster-whisper-small" <<'PY'
from pathlib import Path
import sys

from faster_whisper.utils import download_model

model_dir = Path(sys.argv[1])
if not all((model_dir / file).is_file() for file in ('model.bin', 'config.json', 'tokenizer.json')):
    download_model('small', output_dir=str(model_dir))
print(f'Whisper model: {model_dir}')
PY

"$runtime/venv/bin/python" "$(command -v colcon)" build \
    --base-paths src --packages-select hri_face_voice --symlink-install
