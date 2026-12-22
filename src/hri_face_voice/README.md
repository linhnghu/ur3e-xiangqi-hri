# Gửi biểu cảm và văn bản HRI từ máy B sang máy A

Máy B chạy một node ROS 2 Humble đọc webcam và nhận dạng giọng nói tiếng Việt
bằng Whisper Small trên máy. Câu nói được nhận dạng và văn bản nhập tay cùng
được gửi lên `/hri/text`. Máy A đọc topic bằng ROS 2 CLI. Cả hai máy dùng
domain 30 và Fast DDS Discovery Server
`10.11.103.168:11811` trên máy A. Máy A chỉ cần ROS 2 Humble và các kiểu message
`std_msgs`, không cần chép hay build package HRI.

Package nằm trong `~/ur3_final_project/src/hri_face_voice`. Các lệnh dưới
đây build riêng package HRI. Node HRI và RViz có thể chạy đồng thời trong
các terminal riêng.

## Dữ liệu dành cho máy A

Node phát là `/hri_face_voice_sender` trên máy B. Ở mỗi topic, dữ liệu
nằm trong trường `data`.

| Topic | Kiểu message | QoS của publisher | Dữ liệu |
| --- | --- | --- | --- |
| `/hri/expression` | `std_msgs/msg/String` | Reliable, Volatile, Keep Last 1 | Chuỗi nhãn ASCII |
| `/hri/text` | `std_msgs/msg/String` | Reliable, Volatile, Keep Last 10 | Câu nói đã nhận dạng hoặc câu nhập tay; cùng kiểu chuỗi và có dấu tiếng Việt |
| `/hri/voice_pcm` (tùy chọn) | `std_msgs/msg/UInt8MultiArray` | Best Effort, Volatile, Keep Last 5 | Byte PCM thô từ micro, chỉ phát khi bật `-p publish_pcm:=true` |

- `vui`: biểu cảm vui.
- `buon`: biểu cảm buồn.
- `binh_thuong`: biểu cảm trung tính.
- `khong_ro`: không đủ căn cứ để chọn một trong ba nhãn trên. Đây là một
  giá trị hợp lệ; xử lý riêng với `binh_thuong`.

Một nhãn biểu cảm cần xuất hiện trong ba khung hình liên tiếp để được gửi.
Khi xử lý âm thanh, đăng ký subscriber với QoS `BEST_EFFORT`. Đọc
`bytes(msg.data)` theo định dạng PCM `s16le` (số nguyên có dấu 16 bit,
little endian), **16.000 mẫu/giây, 1 kênh**. Một message chứa **1.280 byte**,
tức **640 mẫu trong 40 ms**. Mỗi cặp byte tạo thành một mẫu âm thanh.

## Thứ tự chạy

1. **Máy A** giữ Discovery Server đang chạy. Nếu chưa mở, chạy trong một terminal riêng.

   ```bash
   source /opt/ros/humble/setup.bash
   fastdds discovery -i 0 -l 10.11.103.168 -p 11811
   ```

2. **Máy B** cài và build lần đầu. Nếu thiếu công cụ trên Ubuntu 22.04, cài
   `python3-venv python3-colcon-common-extensions pulseaudio-utils curl` bằng
   `apt`. Script tạo môi trường Python riêng, tải hai mô hình webcam có
   checksum và tải Whisper Small nếu chưa có.

   ```bash
   cd ~/ur3_final_project
   bash src/hri_face_voice/scripts/setup.bash
   ```

3. **Máy B** bật gửi webcam và micro. Dừng bằng **Ctrl+C**.

   ```bash
   cd ~/ur3_final_project
   bash src/hri_face_voice/scripts/run_sender.bash -p preview:=true
   ```

   Cửa sổ hiện webcam, nhãn biểu cảm và câu nói vừa nhận dạng. Nói một câu
   rồi ngừng khoảng một giây để node xác định hết câu. Hoặc nhập văn bản
   và bấm **Gửi** hay **Enter**. Mở lệnh đọc `/hri/text` trên máy A trước
   khi nói hoặc gửi. Tùy chọn giao diện cần `python3-tk`. Nếu chỉ muốn
   nhập tay, thêm `-p speech:=false`. Đóng cửa sổ để dừng node.

   Thêm `-p surrender_gesture:=true` để hiện trạng thái **Hai tay**.
   Dòng này hiện số tay nhìn thấy. Xòe cả hai lòng bàn tay về webcam và
   giữ trọn hai bàn tay trong khung hình để hiện **Đã nhận hai bàn tay
   xòe**. Cử chỉ gửi `dau_hang` vẫn là một bàn tay xòe giơ cao.

   Dùng `-p camera_index:=2` nếu webcam không ở index 0. Dùng
   `pactl list short sources` để tìm tên micro rồi truyền
   `-p mic_source:=TEN_MICRO` nếu muốn chọn thiết bị cụ thể.

4. **Máy A** mở terminal thứ hai và chạy mỗi lệnh trên một dòng.

   ```bash
   source /opt/ros/humble/setup.bash
   export ROS_DOMAIN_ID=30 ROS_LOCALHOST_ONLY=0
   export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
   export ROS_DISCOVERY_SERVER=10.11.103.168:11811
   export ROS_SUPER_CLIENT=TRUE

   ros2 topic list --no-daemon --spin-time 4
   ros2 topic echo --no-daemon /hri/text std_msgs/msg/String
   ```

   Để xem nhãn biểu cảm trong terminal khác, nạp cùng cấu hình mạng rồi chạy
   `ros2 topic echo --no-daemon /hri/expression std_msgs/msg/String`.

## Chỉnh nhận dạng giọng nói trên máy B

Silero VAD kiểm tra tiếng nói mỗi 160 ms. Node giữ lại tối đa 480 ms trước
khi phát hiện giọng, đợi khoảng 0,8 giây ngừng nói và giới hạn mỗi đoạn
ở 12 giây. Âm thanh nhỏ được tăng mức có giới hạn trước khi đưa vào
Whisper. Các bước xử lý này giữ nguyên dữ liệu thô trên `/hri/voice_pcm`.

Mặc định node nhận tiếng Việt tự do. Nếu thường nghe nhầm từ chuyên biệt,
thêm một danh sách ngắn các từ hay dùng vào `speech_hotwords`. Ví dụ khi
chơi cờ, chạy trên máy B từ `~/ur3_final_project`:

```bash
bash src/hri_face_voice/scripts/run_sender.bash -p preview:=true \
  -p 'speech_hotwords:=cờ ca rô, quân đỏ, quân xanh, ô trống, đầu hàng'
```

Từ gợi ý có thể làm lệch kết quả khi đổi chủ đề. Bỏ tham số này để trở
về chế độ mặc định. Nếu đang chạy với `-p speech:=false`, hãy bỏ tùy chọn
đó để bật nhận dạng.

- Nếu thấy cảnh báo **Mic bị vỡ tiếng**, giảm âm lượng đầu vào trong
  cài đặt âm thanh hoặc giảm `Internal Mic Boost` trong `alsamixer`.
  Node không tự đổi âm lượng hệ thống.
- Nếu nói nhỏ hay bị bỏ sót, kiểm tra đúng nguồn mic rồi thử
  `-p speech_energy_threshold:=20.0`. Mặc định là `40.0` theo đơn vị PCM
  16 bit. Ngưỡng này chỉ loại các đoạn quá nhỏ trước khi Silero phân tích.

## Kết quả kiểm tra

Luồng `/hri/text` đã được kiểm tra riêng trên máy B trong một domain nội bộ.
Subscriber nhận được cả văn bản nhập từ giao diện và câu nói nhận dạng từ
mẫu WAV tiếng Việt qua cùng một topic.

Trong lần kiểm tra luồng biểu cảm và PCM, log trên máy A cho thấy
`ros2 topic info` thấy một publisher
`hri_face_voice_sender` với QoS `BEST_EFFORT` trên `/hri/voice_pcm`. Hai lệnh
`echo` trên máy A đã nhận:

| Topic | Kết quả |
| --- | --- |
| `/hri/expression` | `data: khong_ro`, tức là đã nhận nhãn nhưng biểu cảm chưa được xác định |
| `/hri/voice_pcm` | Mảng `uint8` dài 1.280 byte, tương đương một gói PCM 40 ms |

`Subscription count: 0` là số subscriber tại thời điểm chạy `topic info`.
Lệnh `echo --once` thoát sau khi nhận một gói. Log xác nhận truyền dữ liệu
B → A, còn độ chính xác của ba nhãn cần kiểm tra riêng với biểu cảm trực tiếp.

Cảnh báo `/usr/share/gz/setup.sh: No such file or directory` xuất hiện khi
shell cố nạp một tệp Gazebo không tồn tại. Để đọc các topic này, dùng
`source /opt/ros/humble/setup.bash`.

## Phát âm thanh trên máy A khi cần

Nếu muốn nghe âm thanh thô, khởi động máy B với `-p publish_pcm:=true`, rồi
chép hai file `scripts/ros_network.bash` và
`scripts/receive.py` vào cùng một thư mục trên máy A. Từ thư mục đó chạy:

```bash
source ./ros_network.bash
python3 receive.py | pacat --playback --raw --format=s16le --rate=16000 --channels=1
```

Lệnh phát âm thanh cần `pacat` (gói Ubuntu `pulseaudio-utils`). Dùng tai nghe
khi hai máy đặt gần nhau để tránh tiếng vọng.

Mô hình chạy cục bộ, dùng
[YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet)
và [Progressive Teacher](https://github.com/opencv/opencv_zoo/tree/main/models/facial_expression_recognition)
từ OpenCV Zoo. Webcam chỉ dùng để suy luận nhãn trên máy B.
