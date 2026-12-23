#!/usr/bin/env bash
set -eo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
demo=false
rviz=true
gui=false
offline=false
sensors=true
speed=1.25
debug=false
preview=false
camera_only=false
no_sensors=false
elo=auto
usage() {
    echo 'Dùng bash choi_co_tuong.bash [--demo] [--debug] [--preview] [--camera-only] [--elo=auto|600…2600] [--no-sensors] [--offline] [--no-rviz] [--gazebo-gui] [--speed=1.25]'
}
for option in "$@"; do
    case "$option" in
        --sim|--live) ;;
        --demo) demo=true ;;
        --debug) debug=true ;;
        --camera-only) camera_only=true; preview=true ;;
        --preview) preview=true ;;
        --elo=*) elo="${option#*=}" ;;
        -h|--help) usage; exit 0 ;;
        --offline) offline=true; sensors=false ;;
        --no-sensors) sensors=false; no_sensors=true ;;
        --no-rviz) rviz=false ;;
        --gazebo-gui) gui=true ;;
        --speed=0.5|--speed=0.75|--speed=1|--speed=1.25|--speed=1.5) speed="${option#*=}" ;;
        *) usage >&2; exit 2 ;;
    esac
done
if $no_sensors && $preview; then
    echo 'Bỏ --no-sensors để xem webcam.' >&2
    exit 2
fi
if [[ "$elo" != auto ]] && { [[ ! "$elo" =~ ^[1-9][0-9]{2,3}$ ]] || (( elo < 600 || elo > 2600 )); }; then
    echo 'Hãy dùng --elo=auto hoặc nhập số nguyên từ 600 đến 2600.' >&2
    exit 2
fi
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH PYTHONPATH LD_LIBRARY_PATH
unset ROS_DISCOVERY_SERVER ROS_SUPER_CLIENT FASTRTPS_DEFAULT_PROFILES_FILE FASTDDS_DEFAULT_PROFILES_FILE
unset GIO_MODULE_DIR GIO_EXTRA_MODULES HRI_9ROUTER_API_KEY HRI_CHAT_API_KEY HRI_CHAT_URL HRI_9ROUTER_URL HRI_9ROUTER_MODEL
if [[ -n "${XDG_DATA_DIRS_VSCODE_SNAP_ORIG:-}" ]]; then
    export XDG_DATA_DIRS="$XDG_DATA_DIRS_VSCODE_SNAP_ORIG"
    unset GTK_PATH GTK_EXE_PREFIX GTK_DATA_PREFIX GSETTINGS_SCHEMA_DIR GDK_PIXBUF_MODULE_FILE
fi
source /opt/ros/humble/setup.bash
export PYTHONNOUSERSITE=1 ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=154 RMW_IMPLEMENTATION=rmw_fastrtps_cpp LC_ALL=C.UTF-8
export XQ_RUNTIME="$PWD/.xiangqi" XQ_SPEED="$speed" XQ_OFFLINE="$offline" XQ_AUDIO="$sensors"
export XQ_DEBUG="$debug" XQ_ELO="$elo"
export HRI_LIVE_SCRIPT="$PWD/src/hri_live_voice/scripts/run_gemini_live.bash"
mkdir -p "$XQ_RUNTIME"
exec 9>"$XQ_RUNTIME/game.lock"
flock -n 9 || { echo 'Hãy đóng cửa sổ Cờ tướng đang chạy trước khi mở lại.' >&2; exit 1; }
if $camera_only; then
    echo 'Chỉ kiểm tra webcam tại máy. Đóng cửa sổ để dừng.'
elif $demo; then
    bash src/hri_xiangqi/setup.bash --demo
else
    bash src/hri_xiangqi/setup.bash
fi
export PYTHONPATH="$PWD/src/hri_xiangqi:$PWD/src/hri_ur3e_sim:$PWD/src/hri_live_voice:$PWD/src/hri_face_voice:$XQ_RUNTIME/lib:$PYTHONPATH"
if $sensors || $preview; then
    runtime="$PWD/.hri-face-voice"
    if [[ -x "$runtime/venv/bin/python" ]]; then
        camera="${HRI_CAMERA_INDEX:--1}"
        if [[ ! "$camera" =~ ^(-1|[0-9]+)$ ]]; then
            echo 'HRI_CAMERA_INDEX phải là số thiết bị, ví dụ 0.' >&2
            exit 2
        fi
        camera_cmd=("$runtime/venv/bin/python" -m hri_face_voice.sender --ros-args
            -p "model_dir:=$runtime/models" -p "camera_index:=$camera"
            -p "face_preview:=$preview" -p speech:=false -p publish_pcm:=false -p conversation:=false
            -r /hri/expression:=/xiangqi/expression
            -r /hri/expression_detail:=/xiangqi/expression_detail)
        if $camera_only; then
            exec "${camera_cmd[@]}"
        fi
        "${camera_cmd[@]}" 9>&- &
        sensor_pid=$!
        stop_camera() {
            kill -TERM "$sensor_pid" 2>/dev/null || true
            wait "$sensor_pid" 2>/dev/null || true
        }
        trap stop_camera EXIT
    else
        echo 'Thiếu bộ nhận biểu cảm. Cài bằng bash src/hri_face_voice/scripts/setup.bash' >&2
        if $camera_only; then exit 1; fi
    fi
fi
if $sensors; then
    echo 'Gemini Live nhận âm thanh mic. Dừng Live để ngắt mic. Biểu cảm được xử lý tại máy.'
fi
if $demo; then
    app_py="/usr/bin/python3"
    if [[ -x "$PWD/.hri-face-voice/venv/bin/python" ]]; then
        app_py="$PWD/.hri-face-voice/venv/bin/python"
    fi
    "$app_py" -m hri_xiangqi.app
else
    ros2 launch "$PWD/src/hri_ur3e_sim/sim/xiangqi.launch.py" "rviz:=$rviz" "gui:=$gui"
fi
