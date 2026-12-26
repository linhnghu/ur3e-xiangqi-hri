# Kiểm tra luồng cờ tướng cùng Mây

Ngày 26/12/2026. Mốc đối chiếu là commit `7b35d04` và báo cáo `hri_interaction_audit_report.md`. Kết quả sau sửa được đo trên cây làm việc cục bộ.

## Luồng chơi đã kiểm tra

1. `choi_co_tuong.bash` khởi chạy bàn 2D hoặc ROS 2 và Gazebo. `app.py` nhận dữ liệu biểu cảm, cập nhật `Match` và giao diện.
2. Tin nhắn và giọng nói cùng qua `interpret()`. Gemini Live có thể đọc trước câu trả lời từ `board()`. Khi nhận xong lời nói, `LiveSession.finish()` kiểm tra tuổi lệnh, ván, lượt và thứ tự yêu cầu. `Match.hear()` mới áp dụng thao tác.
3. `Game.plan()` kiểm tra luật bằng pyffish. Khi ăn quân, tay máy chuyển quân bị ăn vào khay rồi chuyển quân tấn công. `Match.positions` theo từng bước đã xác minh. `Game.commit()` chỉ ghi lịch sử khi hoàn tất cả nước.
4. Fairy-Stockfish đánh giá nước Đỏ. `MoodWindow` và `adapt()` điều chỉnh sức chơi của Đen. Gemini chọn trong danh sách hợp lệ hoặc máy dùng nước cục bộ khi mất kết nối. Nước Đen cũng phải qua kiểm tra bàn.
5. Hoàn tác đảo thứ tự các lần chuyển quân. Đầu hàng cập nhật kết quả trước khi mở ván mới. Câu đố chỉ đánh dấu đáp án cho đến khi người chơi ra lệnh đi quân.

## Đối chiếu các nhóm lỗi

| Mã trong báo cáo | Nguyên nhân và thay đổi |
|---|---|
| P0-1, P0-2, P1-3, P1-8, P1-12 | Việc bỏ từ lịch sự làm mất “xin” và “chờ”. Xét ý định trước khi rút gọn. Giải quyết “chơi tiếp” theo trạng thái đố cờ và tạm dừng. |
| P0-3, P1-5, P1-13, P2-7 | Tách vai khỏi quy ước Caro. Tra nước đã ghi của đúng bên. Kiểm tra ngòi Pháo trên bàn, giữ một nước hợp lệ duy nhất và ghi đáp án theo phiên bản bàn sau khi giải đố. |
| P0-4, P0-6, P2-14 | Cho phép thử lại khi tay máy đã dừng. Giữ phần lộ trình chưa xác nhận. Khóa nước mới và hoàn tác nếu bàn còn lệch. Thêm mục Thử lại, cập nhật trạng thái Live và nguồn chọn nước trên Debug, dùng lại client SetIO. |
| P0-5, P1-9, P1-20, P1-23, P2-6 | Giữ bộ đọc stdin qua các lần nối lại. Đợi lượt bị cắt kết thúc trước khi gửi tin thay thế. So khớp tọa độ đọc thành tiếng, loại đoạn vượt câu xác nhận và lọc lệnh ngắn dội lại từ loa. |
| P1-1, P1-2, P1-4, P1-6, P1-7, P1-10, P1-11, P2-5 | Giữ cặp ô để giải thích nước sai. Phân biệt Xe, cột C, số lộ và quân sau. Hỗ trợ từ đệm, “dùng”, “lấy”, “ăn tốt”, “lên mã phải” và trả lời bằng ô đích. Nếu còn nhiều nước thì hỏi lại. |
| P1-14 đến P1-19, P1-24, P2-1 đến P2-4 | Giọng mạnh chỉ góp vào mức kích hoạt. Hai luồng camera lấy tối đa 2 mẫu/giây và bỏ dữ liệu cũ khi ngắt quá 2 giây. Bỏ gói số sai kiểu hoặc không hữu hạn trước khi ghi mẫu. Ưu tiên xu hướng gần đây, xử lý phủ định và thêm các trạng thái tự báo. |
| P1-21, P1-22, P1-25, P1-26, P2-8 đến P2-13 | Giữ tạm dừng qua nước Đen. Bỏ gợi ý cũ, sửa đồng hồ khi quay lại và hoãn nhắc khi camera mất tín hiệu sau khi người chơi rời bàn. Gỡ câu đố khi xếp lại, xác nhận đầu hàng kèm ván mới trên bàn 2D. |

## Xử lý khi tay máy dừng

Chọn **Thử lại** trong menu hoặc nhập lệnh sau khi kiểm tra bàn. Nếu đầu hút đang giữ quân hoặc vị trí không khớp thì bàn vẫn bị khóa. Nếu nước Đỏ chưa chuyển được quân nào, người chơi được chọn lại. Nếu quân bị ăn đã ra khay, chỉ tiếp tục bước còn thiếu. Nếu tay máy đã thả quân trước khi báo lỗi, phải đối chiếu đúng trạng thái sau khi thả mới tính bước đó là xong.

Với `UrDriverArm`, bộ tích hợp phần cứng phải cung cấp `recovery_check(positions)` xác nhận tay máy đã đứng yên, hút đã tắt, đầu hút trống và từng quân trên bàn cũng như trong khay đúng vị trí. Thiếu xác nhận, dữ liệu khớp hoặc ảnh mới thì từ chối phục hồi. Hàm kiểm tra còn yêu cầu cấu hình khớp gần `PARK`. Camera màu riêng lẻ không xác nhận được danh tính quân. Phần này mới kiểm tra bằng đối tượng giả lập.

## Kết quả

| Phép thử | Kết quả |
|---|---|
| Build ROS 2 | 4/4 gói |
| pytest trước sửa | 267 đạt, 2 bỏ qua do thiếu SDK trong môi trường chính |
| pytest sau sửa, có SDK | 331 đạt, 0 bỏ qua. Có một cảnh báo DeprecationWarning của xacro |
| Giao diện 2D và Debug | Đã kiểm tra cửa sổ ẩn, tạm dừng, câu đố, giải thích, kết quả và làm mới trạng thái Live |
| Gazebo Fortress | Đạt cả lần chạy bình thường và lần chủ động gây lỗi ngay trước bước 2 của B3B10. Sau nước Đen và hoàn tác, cả 32 quân khớp thế khai cuộc |
| Kịch bản hội thoại chính | 221/221 với SDK |
| Cảm xúc | 39/39 nhóm. Đúng 49/50 câu, 0/10 lỗi phủ định và 0/30 lệnh bị gán cảm xúc. Bộ câu có tham gia chỉnh quy tắc nên không phải phép đo độc lập |
| Cầu nối Live | 6/6 khi dùng NumPy hệ thống như worker. Môi trường Gemini riêng lẻ đạt 5/6 do không có bản NumPy riêng |
| Kịch bản vòng đời | 27/28 và 8/8 bổ sung |
| Hội thoại mở rộng | 40/41 |
| Sáu chân dung | 86/91 |

Các bộ kịch bản bên ngoài dự án được chạy riêng. Số ca phụ thuộc vào SDK và phiên bản tập lệnh. Không cộng các hàng này vào tổng pytest.

### Các kỳ vọng còn khác trong kịch bản cũ

- Vòng đời kỳ vọng `synced=True` ngay sau khi tự xóa lỗi tay máy dù Mã B10 đã ra khay và nước ăn chưa hoàn thành. Ứng dụng giữ khóa cho đến khi đối chiếu và hoàn tất lộ trình. Đã kiểm tra đường phục hồi trong Gazebo.
- Hội thoại mở rộng kỳ vọng Mã E4 đi F6. Tốt Đỏ E5 cản chân Mã trong chính thế cờ của kịch bản. pyffish không liệt kê E4F6.
- Ba kiểm tra chân dung dùng số nước cố định dù “ăn tốt” đã đi E3E7 và Đen đã đáp. Kiểm thử mới so lịch sử trước và sau khi hủy, rồi xác nhận nước mới. Một kiểm tra khác đòi `winner` trong bản xem trước khi đầu hàng. Kết quả được ghi sau khi kết thúc câu nói. Kiểm tra cuối muốn tự đổi sang vai đối thủ. Mây vẫn tôn trọng lựa chọn vai, có thể nói “Chơi kịch tính” để đổi.
- Bốn phép kiểm chứng rời dùng nước I8D8 hoặc gọi API không khớp mã hiện tại. Đã kiểm tra lại bằng H8D8, khung PCM tổng hợp, `MoodWindow.observe()` và trường `score` cùng `tag` trong kết quả phân tích lời nói.

Chưa thử với người nói thật, phiên Gemini trên mạng hay UR3e thật. Lọc âm theo bản chép lời chỉ tác động đến phần âm chưa phát khi nhận ra sai khác.

## Chạy lại

Từ thư mục gốc, sau khi cài ROS 2 Humble, môi trường nhận diện và SDK Gemini như README, chạy các lệnh sau. Các bài kiểm thử dùng SDK với phiên giả lập và đường ống cục bộ.

```bash
source /opt/ros/humble/setup.bash
export XQ_RUNTIME="$PWD/.xiangqi"
bash src/hri_xiangqi/setup.bash
colcon build --base-paths src --packages-up-to hri_xiangqi --symlink-install
source install/local_setup.bash
sdk="$HOME/.local/share/hri-xiangqi/gemini-live-venv"
if [[ ! -x "$sdk/bin/python" ]]; then sdk="$HOME/.local/share/hri-caro/gemini-live-venv"; fi
export PYTHONPATH="$XQ_RUNTIME/lib:$PYTHONPATH:$sdk/lib/python3.10/site-packages"
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .hri-face-voice/venv/bin/python -m pytest -q src
```

Để thử Gazebo, đóng phiên cờ tướng khác. Chạy khối sau trong **cả hai terminal** ở thư mục gốc.

```bash
source /opt/ros/humble/setup.bash
source install/local_setup.bash
unset ROS_DISCOVERY_SERVER ROS_SUPER_CLIENT FASTRTPS_DEFAULT_PROFILES_FILE FASTDDS_DEFAULT_PROFILES_FILE
export ROS_DOMAIN_ID=154 ROS_LOCALHOST_ONLY=1 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export XQ_RUNTIME="$PWD/.xiangqi"
export PYTHONPATH="$XQ_RUNTIME/lib:$PYTHONPATH"
```

Terminal 1 mở thế giới mới.

```bash
ros2 launch "$PWD/src/hri_ur3e_sim/sim/xiangqi.launch.py" rviz:=false gui:=false play:=false
```

Terminal 2 chạy thử. Bỏ `--inject-fault` để chạy đường bình thường. Dừng thế giới bằng Ctrl+C sau khi có kết quả.

```bash
python3 src/hri_ur3e_sim/test/sim_smoke.py --inject-fault
```
