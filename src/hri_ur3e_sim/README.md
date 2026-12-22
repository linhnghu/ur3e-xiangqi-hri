# `hri_ur3e_sim` — Điều khiển tay máy UR3e & Mô phỏng Gazebo Fortress

Package chuyên trách phần **điều khiển robot, động học, lập kế hoạch quỹ đạo, thị giác bàn cờ và mô phỏng Gazebo Fortress** cho hệ thống Cờ tướng cùng Mây.

## Thành phần chính

- **`hri_ur3e_sim/layout.py`**: Nghiệm động học ngược giải tích 6-DOF cho UR3e (`joints()`, cấu hình DH `tool=0.122 m`, đầu hút thẳng đứng elbow-up) và lập quỹ đạo bậc 5 có bo góc mượt Bezier bậc 2 (`trajectory_profile()`), tự co giãn theo giới hạn vận tốc/gia tốc khớp.
- **`hri_ur3e_sim/arm.py`**: Lớp trừu tượng `ArmBackend` cùng hai driver:
  - `SimArm`: Gửi quỹ đạo `FollowJointTrajectory` tới `joint_trajectory_controller`, đọc `/joint_states` thực tế làm điểm bắt đầu, điều khiển van hút `/xiangqi/suction`, thử gắp lại (`MAX_GRASP_ATTEMPTS = 2`), kiểm tra đủ 32 quân qua `/xiangqi/scene` trong 3 khung liên tiếp và phục hồi lỗi an toàn (`recover()`).
  - `UrDriverArm`: Khung kết nối `ur_robot_driver` + `ur_msgs/srv/SetIO` cho phần cứng UR3e thật.
- **`hri_ur3e_sim/model.py`**: Sinh mô hình bàn 9×10, 32 quân cờ, đầu hút đơn và gắn vào UR3e (URDF/SDF cho Gazebo Fortress & RViz).
- **`hri_ur3e_sim/vision.py`**: `BoardVision` đọc `/xiangqi/camera`, hỗ trợ hiệu chuẩn homography (`fit_homography()`), phát hiện che khuất tay máy và đối chiếu 90 giao điểm bàn cờ.
- **`hri_ur3e_sim/visual.py`**: Đồng bộ marker trực quan bàn cờ trên RViz.
- **`sim/`**:
  - `xiangqi.launch.py`: Khởi chạy Gazebo Fortress, `robot_state_publisher`, `ros_gz_bridge`, `controller_manager` spawners, RViz và ứng dụng `hri_xiangqi`.
  - `suction.cpp` & `CMakeLists.txt`: Plugin C++ Gazebo tạo ràng buộc đầu hút và xuất `/xiangqi/scene`.
  - `controllers.yaml`: Cấu hình `joint_state_broadcaster` và `joint_trajectory_controller` (500 Hz).
  - `xiangqi.rviz` & `tool.rviz`: Cấu hình hiển thị toàn cảnh và cận cảnh đầu hút.
- **`test/sim_smoke.py`**: Kiểm thử vòng lặp gắp, ăn quân, nước Đen và hoàn tác đủ 32 quân trực tiếp trên Gazebo headless (`play:=false`).
