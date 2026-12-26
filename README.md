# Cờ tướng cùng Mây

**Mây** là đối thủ cờ tướng có thể giải thích nước đi, đặt câu đố và điều chỉnh độ khó theo diễn biến ván cờ. Bạn cầm **Đỏ** và đi trước, Mây cầm **Đen**. Để khai cuộc, bạn có thể chọn quân bằng chuột, gõ tọa độ hoặc nói “Pháo 2 bình 5”.

Dự án tương tác người – robot (HRI) này sử dụng **ROS 2 Humble**. Bạn có thể chơi trên bàn cờ 2D hoặc xem tay máy **UR3e** thực hiện từng nước trong **Gazebo Fortress**. Mã kết nối UR3e thật hiện mới là khung tích hợp.

[Chơi thử](#chơi-thử-trên-bàn-2d) · [Lệnh tiếng Việt](#điều-khiển-ván-cờ) · [Mô phỏng UR3e](#mô-phỏng-ur3e) · [Giọng nói và webcam](#giọng-nói-và-webcam) · [Kiến trúc](#kiến-trúc) · [Kiểm thử](#kiểm-thử)

| Bàn cờ và hội thoại tiếng Việt | Tay máy UR3e trong RViz |
|:---:|:---:|
| ![Mây dùng Xe ăn lại Pháo Đỏ ở B10](src/hri_xiangqi/docs/co-tuong.png) | ![UR3e, bàn cờ, hai khay quân và góc nhìn từ camera trên cao](src/hri_xiangqi/docs/ur3e.png) |

## Chơi thử trên bàn 2D

Máy cần **Ubuntu 22.04** có giao diện đồ họa, **Python 3.10** và **ROS 2 Humble Desktop** đã cài tại `/opt/ros/humble`. Bạn có thể chơi bản 2D mà chưa cần Gazebo, webcam, micrô hay khóa API.

```bash
git clone https://github.com/linhnghu/ur3e-xiangqi-hri.git
cd ur3e-xiangqi-hri
sudo apt update
sudo apt install python3-pip python3-tk python3-numpy fonts-noto-cjk
bash choi_co_tuong.bash --demo --offline
```

Lần đầu, [script cài đặt](src/hri_xiangqi/setup.bash) cần Internet để tải `pyffish` và Fairy-Stockfish nếu máy còn thiếu. Các tệp tải về nằm trong `.xiangqi/`. Những lần sau, chỉ cần chạy dòng cuối từ thư mục gốc dự án.

### Thử một lượt ăn quân

1. Khi thấy **Chơi cục bộ** và **Lượt bạn**, nhập `B3 sang B10` rồi nhấn **Enter**.
2. Pháo Đỏ ở B3 dùng Pháo Đen ở B8 làm ngòi để ăn Mã Đen ở B10. Chờ Mây đáp lại.
3. Nhập `Hoàn tác`. Cả hai nước được rút lại và 32 quân trở về thế khai cuộc.

Đóng cửa sổ bàn cờ trước khi mở phiên khác. Các phần bên dưới giả định bạn đã cài bản 2D và đang ở thư mục gốc dự án.

## Điều khiển ván cờ

Bấm vào quân rồi bấm ô đích, hoặc gõ lệnh vào khung trò chuyện. Theo hướng nhìn mặc định của Đỏ, cột **A–I** chạy từ trái sang phải và hàng **1–10** từ dưới lên trên. Nhấn **Ctrl+Enter** để chỉ trò chuyện khi muốn bàn về một nước đi.

| Bạn nói hoặc gõ | Mây phản hồi |
|---|---|
| `Pháo 2 bình 5` | Ở thế khai cuộc, chuyển Pháo từ H3 sang E3. |
| `Đưa Pháo vào giữa` | Nếu cả hai Pháo đều đi được, Mây hỏi lại. Trả lời `Bên phải nhé` để chọn Pháo H3 ở thế khai cuộc. |
| `Gợi ý` rồi `Đánh nước đó` | Đề xuất một nước trước. Mây chỉ thực hiện khi bạn xác nhận trong 120 giây và thế cờ vẫn còn nguyên. |
| `Đố mình` · `Đáp án` · `Thôi đố` | Mở câu đố, đánh dấu lời giải hoặc quay lại ván cờ. Xem đáp án vẫn giữ nguyên vị trí các quân. |
| `Vừa rồi mình đi gì?` · `Bạn vừa đi ô nào?` | Nhắc lại nước gần nhất đã ghi nhận của đúng bên. |
| `Chờ mình tí` · `Chơi tiếp` | Tạm dừng hoặc tiếp tục ván cờ. Thời gian nghỉ được loại khỏi thời gian suy nghĩ. |
| `Làm huấn luyện viên nhé` · `Chơi kịch tính đi` | Đổi phong cách trò chuyện sang huấn luyện viên hoặc đối thủ. |
| `Xin thua` · `Dọn bàn chơi ván mới đi` | Ghi nhận đầu hàng hoặc xếp lại bàn cho ván mới. |

[Minh họa câu đố Pháo B3](src/hri_xiangqi/docs/do-minh.png) · [Các tình huống hội thoại đã kiểm thử](src/hri_xiangqi/test/test_xiangqi_dialogue.py)

## Mô phỏng UR3e

Sau khi cấu hình kho gói ROS 2 Humble và Gazebo Fortress, cài thêm các thư viện mô phỏng và khởi chạy bàn cờ.

```bash
sudo apt install build-essential cmake python3-pil ignition-tools \
  libignition-gazebo6-dev libignition-gazebo6-plugins \
  ros-humble-ros-gz ros-humble-ign-ros2-control ros-humble-ros2-control \
  ros-humble-ros2-controllers ros-humble-ur-description ros-humble-xacro
bash choi_co_tuong.bash --offline
```

Lần đầu chạy mô phỏng, script biên dịch [plugin đầu hút](src/hri_ur3e_sim/sim/suction.cpp). Gazebo chạy nền, còn RViz hiển thị tay máy và bàn cờ. Chờ **Lượt bạn** rồi thử lại `B3 sang B10` để quan sát hai bước gắp.

1. UR3e đưa Mã Đen từ B10 vào khay.
2. UR3e chuyển Pháo Đỏ từ B3 tới B10.

Sau mỗi bước, ứng dụng dùng dữ liệu từ Gazebo để đối chiếu vị trí của cả 32 quân, kể cả quân trong khay. Lịch sử ván cờ chỉ cập nhật khi cả nước đi hoàn tất.

**Nếu tay máy dừng giữa hai bước**, kiểm tra bàn rồi chọn **Thử lại** trong menu **⋯**. Khi vị trí các quân khớp và đầu hút trống, ứng dụng tiếp tục phần còn thiếu. Nếu Mã đã ở trong khay, tay máy chỉ cần di chuyển Pháo.

[Ảnh cận cảnh đầu hút](src/hri_xiangqi/docs/dau-hut.png) · [Động học và điều khiển](src/hri_ur3e_sim/README.md) · [Quy trình phục hồi sau lỗi](src/hri_xiangqi/docs/kiem-tra-hri.md#xử-lý-khi-tay-máy-dừng)

## Giọng nói và webcam

Hai tính năng này có thể dùng riêng. **Gemini Live** xử lý hội thoại qua mạng. **Webcam** cung cấp tín hiệu biểu cảm được xử lý tại máy.

### Hội thoại với Gemini Live

Cần khóa API Gemini và thiết bị âm thanh nếu muốn nói chuyện. Trên Ubuntu, tiện ích dưới đây yêu cầu nhập khóa ẩn và lưu vào kho khóa đăng nhập. Ứng dụng cũng đọc biến môi trường `GEMINI_API_KEY` khi chưa có khóa trong kho.

```bash
sudo apt install python3-venv python3-gi gir1.2-secret-1 pulseaudio-utils
python3 src/hri_live_voice/hri_live_voice/gemini_key.py
bash src/hri_live_voice/scripts/run_gemini_live.bash --check
```

Lệnh `--check` cài SDK nếu cần và gửi một câu mẫu đến Gemini mà không mở micrô hay loa. Có thể chọn mô hình Live mà tài khoản hỗ trợ qua biến `HRI_GEMINI_LIVE_MODEL`.

### Nhận diện biểu cảm

```bash
sudo apt install curl python3-venv python3-colcon-common-extensions
bash src/hri_face_voice/scripts/setup.bash
bash choi_co_tuong.bash --camera-only
```

Script tạo môi trường Python và tải các mô hình vào `.hri-face-voice/`. Đóng cửa sổ xem thử trước khi chơi. Nếu chọn nhầm thiết bị, xem `ls -l /dev/v4l/by-id/*-video-index0` rồi thử `HRI_CAMERA_INDEX=0 bash choi_co_tuong.bash --camera-only` cho `/dev/video0`.

### Chọn chế độ chạy

| Mục đích | Lệnh |
|---|---|
| Bàn 2D, xử lý cục bộ | `bash choi_co_tuong.bash --demo --offline` |
| Bàn 2D, webcam và bảng chẩn đoán, tắt Live | `bash choi_co_tuong.bash --demo --offline --preview --debug` |
| Bàn 2D, trò chuyện với Live bằng văn bản, tắt micrô và webcam | `bash choi_co_tuong.bash --demo --no-sensors` |
| Bàn 2D, giọng nói và webcam | `bash choi_co_tuong.bash --demo --preview` |
| UR3e, RViz và cửa sổ Gazebo, xử lý cục bộ | `bash choi_co_tuong.bash --offline --gazebo-gui` |
| UR3e, RViz, giọng nói và webcam chạy nền | `bash choi_co_tuong.bash` |

- `--elo=auto` điều chỉnh độ khó theo từng lượt. Để cố định mức chơi, chọn số nguyên từ 600 đến 2600, chẳng hạn `--elo=1600`. Elo ở đây là ước lượng nội bộ.
- `--speed=1.25` là tốc độ mặc định của tay máy mô phỏng. Các mức còn lại là `0.5`, `0.75`, `1` và `1.5`. Dùng `--no-rviz` để ẩn RViz.
- `--preview` mở hình webcam kể cả khi đi cùng `--offline`. Thêm `--debug` để theo dõi tín hiệu cảm xúc, mức chơi và nguồn chọn nước của Mây.

Xem các tùy chọn bằng `bash choi_co_tuong.bash --help`.

### Dữ liệu và quyền riêng tư

Khi Live hoạt động, ứng dụng gửi nội dung hội thoại và ngữ cảnh ván cờ đến Google. Nếu bật micrô, âm thanh cũng được gửi đến Google. Hình ảnh webcam được xử lý tại máy.

**Tắt loa** vẫn giữ micrô hoạt động. Chọn **⋯ → Dừng Live** để ngắt phiên hoặc dùng `--offline` để tắt Live ngay từ đầu. Với `--no-sensors`, ứng dụng vẫn kết nối Live để trò chuyện bằng văn bản.

Ứng dụng lưu tên người chơi, mức chơi ước lượng và thống kê ván đấu trong `.xiangqi/profile.json`. Nút **Lưu JSON** trong [bảng chẩn đoán](src/hri_xiangqi/docs/debug-elo.png) tạo tệp `.xiangqi/debug_snapshot_*.json` có thể chứa nội dung hội thoại. Kiểm tra tệp trước khi chia sẻ.

## Kiến trúc

```mermaid
flowchart TD
    UI["Bàn cờ 2D<br/>Chuột và văn bản"] <--> Match("Match<br/>Điều phối ván cờ")
    Live["Gemini Live<br/>Hội thoại tiếng Việt"] <--> Match
    Mood["MoodWindow<br/>Trạng thái người chơi"] --> Match
    Match <--> Rules["pyffish<br/>Kiểm tra luật cờ"]
    Match <--> Engine["Fairy-Stockfish<br/>Phân tích thế cờ"]
    Match <--> Arm["SimArm<br/>Gắp và xác nhận"]
    Arm <--> Sim["Gazebo Fortress<br/>UR3e và 32 quân"]
    classDef core fill:#125c51,stroke:#103d37,color:#ffffff
    classDef robot fill:#fff1ce,stroke:#b17435,color:#53300f
    class Match core
    class Arm,Sim robot
```

### Cách Mây chọn nước đi

[Game](src/hri_xiangqi/hri_xiangqi/game.py) kiểm tra luật bằng pyffish và dùng Fairy-Stockfish để đánh giá thế cờ. Đến lượt Đen, Gemini Live có thể chọn một nước trong danh sách đã xếp hạng. Khi chơi cục bộ hoặc khi Live quá thời gian chờ, [Match](src/hri_xiangqi/hri_xiangqi/match.py) dùng nước đầu danh sách nếu thế cờ vẫn khớp. Chỉ `Match` gửi lệnh chuyển quân cho tay máy.

### Cách Mây thích ứng với người chơi

[MoodWindow](src/hri_xiangqi/hri_xiangqi/adaptation.py) kết hợp biểu cảm khuôn mặt, nội dung câu nói, giọng điệu và nhịp chơi tùy theo dữ liệu sẵn có. Mây dùng các tín hiệu này để điều chỉnh độ khó, cách trò chuyện và thời điểm gợi ý. Ví dụ, Mây giãn các lần nhắc khi bạn tập trung. Khi bạn nói `Mình đang mệt`, hệ thống ưu tiên thông tin này trong lượt hiện tại, tối đa 30 giây.

### Các gói ROS 2

| Gói ROS 2 | Thành phần chính |
|---|---|
| [hri_xiangqi](src/hri_xiangqi/hri_xiangqi/) | Giao diện, luật cờ, hội thoại tiếng Việt, câu đố và điều chỉnh độ khó |
| [hri_ur3e_sim](src/hri_ur3e_sim/README.md) | Mô hình UR3e, động học, quỹ đạo, đầu hút và camera bàn cờ |
| [hri_live_voice](src/hri_live_voice/README.md) | Phiên Gemini Live, điều phối lượt nói, lọc vọng và phân tích giọng |
| [hri_face_voice](src/hri_face_voice/README.md) | Chọn webcam, nhận diện khuôn mặt và ước lượng biểu cảm |

<details>
<summary>Theo dõi trạng thái ván cờ qua ROS 2</summary>

Mở terminal thứ hai trên cùng máy khi bàn cờ đang chạy. Script khởi chạy sử dụng Fast DDS trên localhost với `ROS_DOMAIN_ID=154`.

```bash
source /opt/ros/humble/setup.bash
unset ROS_DISCOVERY_SERVER ROS_SUPER_CLIENT FASTRTPS_DEFAULT_PROFILES_FILE FASTDDS_DEFAULT_PROFILES_FILE
export ROS_DOMAIN_ID=154 ROS_LOCALHOST_ONLY=1 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 topic echo --no-daemon --once --full-length \
  --qos-reliability reliable --qos-durability transient_local \
  /xiangqi/state std_msgs/msg/String
```

| Topic | Dữ liệu |
|---|---|
| `/xiangqi/state` | Thế cờ FEN, lượt đi, vị trí quân và thao tác đang chờ |
| `/xiangqi/expression`, `/xiangqi/expression_detail` | Nhãn và thông tin biểu cảm từ webcam |
| `/joint_states`, `/xiangqi/suction` | Trạng thái khớp và lệnh điều khiển đầu hút |
| `/xiangqi/scene` | Vị trí quân và trạng thái đầu hút mà mô phỏng dùng để xác nhận thao tác |
| `/xiangqi/camera`, `/xiangqi/vision` | Ảnh từ camera trên cao và kết quả quan sát bàn cờ |

</details>

## Kiểm thử

Để kiểm tra luật cờ và hội thoại sau khi cài bản 2D, chạy các lệnh sau từ thư mục gốc. Các bài kiểm thử này dùng phiên Live giả lập.

```bash
sudo apt install python3-pytest
source /opt/ros/humble/setup.bash
export XQ_RUNTIME="$PWD/.xiangqi"
bash src/hri_xiangqi/setup.bash --demo
export PYTHONPATH="$PWD/src/hri_xiangqi:$PWD/src/hri_ur3e_sim:$PWD/src/hri_live_voice:$XQ_RUNTIME/lib:$PYTHONPATH"
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 /usr/bin/python3 -m pytest -q \
  src/hri_xiangqi/test/test_xiangqi.py src/hri_xiangqi/test/test_xiangqi_dialogue.py
```

[Kiểm tra HRI vòng 2](src/hri_xiangqi/docs/kiem-tra-hri-vong-2.md) ghi nhận **442 ca pytest đạt** với SDK Gemini và phiên Live giả lập. Cả ba kịch bản Gazebo đều đạt. Ván bình thường và ván có lỗi giữa hai bước ăn quân đều hoàn tác về đủ 32 quân. Khi quỹ đạo quá hạn, bộ điều khiển nhận yêu cầu hủy và ván cờ giữ nguyên lịch sử.

Xem [hướng dẫn chạy lại](src/hri_xiangqi/docs/kiem-tra-hri-vong-2.md#chạy-lại) và [kết quả vòng 1](src/hri_xiangqi/docs/kiem-tra-hri.md). Các kết quả này chưa xác nhận vận hành trên UR3e thật, hội thoại Gemini trực tuyến hay độ chính xác nhận diện với người chơi thực tế.

## Giấy phép

Dự án phát hành theo [Apache License 2.0](LICENSE). Các thành phần bên thứ ba như [Fairy-Stockfish](https://github.com/fairy-stockfish/Fairy-Stockfish), [pyffish](https://pypi.org/project/pyffish/0.0.91/), [OpenCV Zoo](https://github.com/opencv/opencv_zoo) và [HSEmotion](https://github.com/HSE-asavchenko/face-emotion-recognition) có giấy phép riêng.
