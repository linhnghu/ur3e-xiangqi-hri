#!/usr/bin/env bash
set -e

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
workspace="$(cd -- "$script_dir/../../.." && pwd)"
runtime="$workspace/.hri-face-voice"
source "$script_dir/ros_network.bash"
source "$workspace/install/local_setup.bash"
export PYTHONNOUSERSITE=1
exec ros2 run --prefix "$runtime/venv/bin/python" hri_face_voice sender \
    --ros-args -p "model_dir:=$runtime/models" "$@"
