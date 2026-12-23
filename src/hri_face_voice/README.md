# `hri_face_voice` — Nhận diện biểu cảm khuôn mặt cục bộ

Package ROS 2 Humble chạy hoàn toàn **tại máy** để đọc webcam và phát nhãn biểu cảm khuôn mặt lên `/xiangqi/expression` cùng telemetry JSON chi tiết lên `/xiangqi/expression_detail` (remap từ `/hri/expression` và `/hri/expression_detail`) phục vụ kênh thị giác của **Cờ tướng cùng Mây**. Ảnh webcam **không** được gửi lên đám mây.

## Thành phần chính

- **`hri_face_voice/sender.py`**: Node ROS 2 `hri_face_voice_sender` đọc webcam ở chế độ nền (tùy chọn `--preview` để xem hình nhận diện), xuất `std_msgs/msg/String` trên `/hri/expression` và `/hri/expression_detail` (`label`, `confidence`, `valence`, `arousal`, `fatigue`, `focus`, `backend`).
- **`hri_face_voice/face.py`**:
  - **Chọn khuôn mặt chính (`select_primary_face`)**: ưu tiên người chơi gần trung tâm/tiền cảnh khi có người đứng phía sau.
  - **Phát hiện hướng nhìn (`head_pose_engaged`)**: dùng 5 landmark của YuNet để phát hiện khi người chơi quay mặt đi (`mat_tap_trung`).
  - **Hiệu chuẩn cá nhân (`BaselineCalibrator`)**: học độ lệch buồn/căng thẳng tự nhiên trên 18 khung hình nghỉ đầu tiên để giảm báo nhầm.
  - **Ensemble 50/50 (`HSEmotion` + `MobileFaceNet`)**: kết hợp `enet_b0_8_va_mtl.onnx` (8 lớp + `Valence/Arousal` trực tiếp) và `MobileFaceNet` (7 lớp) khi có đủ model, tự fallback về `MobileFaceNet` nếu thiếu (`FER2013` 5 lớp: `66.7%`, Macro-F1 `0.652`, `r = 0.742`).
  - **Phân tích Blendshapes (`BlendshapeTracker` + `MediaPipe FaceLandmarker`)**: theo dõi chớp mắt/ngáp (PERCLOS → `met_moi`) và nhíu mày tập trung cờ (`browDown` → `tap_trung`), tách bạch khỏi buồn/căng thẳng.
  - **Làm mượt (`StableExpression`)**: yêu cầu 3 khung liên tiếp cùng nhãn trước khi phát ra topic.
- **`hri_face_voice/camera.py`**: Tự dò thiết bị V4L2 ổn định và kết nối lại mỗi giây khi mất khung hình.
- **`hri_face_voice/preview.py`**: Cửa sổ xem trước đủ 10 nhãn tiếng Việt (`Vui`, `Hào hứng`, `Tập trung`, `Bình thường`, `Lo lắng`, `Căng thẳng`, `Buồn`, `Mệt mỏi`, `Mất tập trung`, `Chưa rõ`).
- **`test/`**: Kiểm thử đơn vị cho `camera.py` và `speech.py`.

## Cài đặt & Kiểm tra riêng

```bash
cd ~/ur3_final_project
bash src/hri_face_voice/scripts/setup.bash
bash choi_co_tuong.bash --camera-only
```

Nếu máy có nhiều webcam, chọn thiết bị cụ thể bằng `HRI_CAMERA_INDEX`:

```bash
ls -l /dev/v4l/by-id/*-video-index0
HRI_CAMERA_INDEX=0 bash choi_co_tuong.bash --camera-only
```

Chạy kiểm thử đơn vị:

```bash
source /opt/ros/humble/setup.bash
source install/local_setup.bash
PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .hri-face-voice/venv/bin/python -m pytest -q src/hri_face_voice/test
```
