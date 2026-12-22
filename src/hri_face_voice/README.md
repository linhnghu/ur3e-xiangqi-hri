# `hri_face_voice` — Nhận diện biểu cảm khuôn mặt cục bộ

Package ROS 2 Humble chạy hoàn toàn **tại máy** để đọc webcam và phát nhãn biểu cảm khuôn mặt lên `/xiangqi/expression` (remap từ `/hri/expression`) phục vụ kênh thị giác của **Cờ tướng cùng Mây**. Ảnh webcam **không** được gửi lên đám mây.

## Thành phần chính

- **`hri_face_voice/sender.py`**: Node ROS 2 `hri_face_voice_sender` đọc webcam ở chế độ nền (tùy chọn `--preview` để xem hình nhận diện) và xuất `std_msgs/msg/String` với QoS Reliable, depth 1.
- **`hri_face_voice/face.py`**:
  - **Chọn khuôn mặt chính (`select_primary_face`)**: ưu tiên người chơi gần trung tâm/tiền cảnh khi có người đứng phía sau.
  - **Phát hiện hướng nhìn (`head_pose_engaged`)**: dùng 5 landmark của YuNet để phát hiện khi người chơi quay mặt đi (`mat_tap_trung`).
  - **Hiệu chuẩn cá nhân (`BaselineCalibrator`)**: học độ lệch buồn/căng thẳng tự nhiên trên 18 khung hình nghỉ đầu tiên để giảm báo nhầm.
  - **Phân loại 7 lớp (`MobileFaceNet`)**: xuất `vui`, `ngac_nhien` (surprise), `binh_thuong`, `cang_thang` (angry), `buon`, `mat_tap_trung` hoặc `khong_ro`, kèm bộ lọc tránh nhầm nhíu mày/cúi nhìn bàn cờ tập trung.
  - **Làm mượt (`StableExpression`)**: yêu cầu 3 khung liên tiếp cùng nhãn trước khi phát ra topic.
- **`hri_face_voice/camera.py`**: Tự dò thiết bị V4L2 ổn định và kết nối lại mỗi giây khi mất khung hình.
- **`hri_face_voice/preview.py`**: Cửa sổ xem trước nhãn tiếng Việt (`Vui`, `Hào hứng`, `Bình thường`, `Căng thẳng`, `Buồn`, `Mất tập trung`, `Chưa rõ`).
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
