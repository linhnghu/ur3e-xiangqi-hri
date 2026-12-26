# Kiểm tra HRI cờ tướng vòng 2

Ngày 26/12/2026 · Mốc đối chiếu `8e1b4cb` · ROS 2 Humble

Đợt kiểm tra này theo dõi 42 mục trong báo cáo vòng 2, từ lúc người chơi chọn quân hoặc nói với Mây đến lúc ván cờ ghi nhận nước đi. Các mã P2 bên dưới theo thứ tự đánh số trong báo cáo.

## Kết quả

| Phép kiểm tra | Kết quả | Phạm vi |
| --- | --- | --- |
| Biên dịch bằng colcon | 4/4 gói | Cờ tướng, Live, khuôn mặt và tay máy |
| pytest trong kho mã | 442 đạt, 0 bỏ qua | Bao gồm Tk, SDK Gemini với phiên giả lập, mẫu âm thanh và phản hồi ROS giả lập. Có một cảnh báo từ xacro |
| Gazebo bình thường | Đạt | Đố cờ, hủy, hỏi khi đang gắp, ăn quân, Đen đáp và hoàn tác đủ 32 quân |
| Gazebo với `--inject-fault` | Đạt | Khôi phục sau khi đưa quân bị ăn ra khay, tiếp tục bước thứ hai và hoàn tác |
| Gazebo với `--inject-timeout` | Đạt | Bộ điều khiển đã nhận lệnh hủy. Quỹ đạo kết thúc, lịch sử nước đi vẫn trống |

Các phép thử này chưa đo độ chính xác của giọng nói, khử vang và nhận diện cảm xúc với người chơi thật. Chưa kiểm chứng hội thoại Live qua mạng hay chuyển động trên UR3e thật.

## Hành vi người chơi có thể kiểm tra

- Chọn Pháo H3 rồi nói “ăn con kia”. Mây hỏi ô đích và giữ H3. Trả lời “sang E3” để đi H3E3. Ở thế khai cuộc, chọn H3 rồi nói “ăn Mã” xác định duy nhất H3H10. Câu hỏi “sang E3?” và lệnh phủ định giữ nguyên bàn.
- Nói “Pháo sang giữa” để xem hai ô nguồn B3 và H3. Nếu đổi ý, chọn Tượng C1 rồi bấm E3. Mây đi C1E3. Khi một quân có nhiều đích, bàn cờ đánh dấu các ô đích.
- Nói “Đố mình” rồi “Mây ơi, B10” ở thế khai cuộc. Trả lời đúng chỉ tính điểm câu đố. “Tạm dừng” kết thúc câu đố, “quay lại rồi” tiếp tục ván cờ.
- Hỏi “Mã ở H10 có bị Pháo H3 ăn không?” để kiểm tra chiều H3H10. So sánh Pháo H3 với Pháo B3 không tạo gợi ý đi quân.
- Chọn mức dễ thủ công để đặt Elo của Mây theo `clamp(min(Elo người chơi − 350, 900), 600, 2600)`. Người chơi 2200 gặp Mây 900. Đánh giá Elo trong ứng dụng phục vụ luyện tập.
- Cảm xúc người chơi tự báo có hiệu lực trong lượt hiện tại, tối đa 30 giây. Khi bắt đầu nước đáp của Đen, Mây xóa báo cáo cũ. Tín hiệu suy ra từ lời nói giảm dần và hết hạn sau 90 giây. Nếu thiếu dữ liệu, điểm cảm xúc là `None`. Điểm 50 biểu thị tín hiệu trung tính đã quan sát được.

## Đối chiếu 42 mục

| Mã báo cáo | Hành vi sau sửa |
| --- | --- |
| R2-P0-1 | Giữ phần âm thanh đang chờ phát cùng hai giây lịch sử. Thử các đoạn PCM dài 2,8 và 5 giây, ngắt lời và nói đồng thời. |
| R2-P0-2 | Xét hướng câu chủ động, bị động và quan hệ giữa các ô. Loại câu so sánh khỏi thông tin nước đi gửi cho Live. |
| R2-P1-1 | Phân biệt lượt bị cắt và lượt mới khi nhận `interrupted` hoặc `end` muộn. Kiểm tra cả trả lời bằng chữ và lời bình tự động. |
| R2-P1-2 | Đối chiếu tên quân với ô nguồn trước khi giải thích luật hoặc suy ra quân bị ăn. |
| R2-P1-3 đến R2-P1-6 | Thoát đố khi chơi tiếp, giải đáp theo quân được đố dù nhiều quân cùng ăn được, hiểu từ gọi Mây và yêu cầu xem đáp án. |
| R2-P1-7, R2-P1-8 | Giải thích Pháo bị giằng, ô cản mắt Tượng và ô chắn đường Pháo. |
| R2-P1-9 đến R2-P1-12 | Hiểu dấu chấm chen giữa lệnh nói, các cách nói ăn quân, kỳ phổ Tượng không dấu và đuôi “Mây ơi”. Phân biệt nghề nghiệp với tên người chơi. |
| R2-P1-13 đến R2-P1-15 | Hạn chế nhận nhầm mệt mỏi lúc chớp mắt hoặc nói. Trả về chưa rõ khi hai mô hình cho kết quả đối lập gần ngang nhau. |
| R2-P1-16, R2-P1-17 | Phân biệt “mát rồi” với “mất rồi”, xét chủ thể bị ăn quân hoặc đi sai. |
| R2-P1-18, R2-P1-19 | Tính hạn chọn nước 5 giây ngay khi đang kết nối. Yêu cầu đọc bàn quá 3 giây hết hạn riêng, phản hồi cũ không được dùng cho yêu cầu mới. |
| R2-P1-20 | Cả hai trình điều khiển đều yêu cầu hủy quỹ đạo quá hạn, kể cả khi chấp nhận muộn. Chặn lệnh tiếp theo trong khi chưa có kết quả cuối. |
| R2-P1-21 | Chỉ xác nhận bàn với ảnh không bị che có tuổi từ 0 đến dưới 1,5 giây và đủ màu quân theo vị trí dự kiến. |
| R2-P1-22 đến R2-P1-25 | Dùng chung ô chọn theo phiên bản bàn cờ giữa chuột, chữ và Live. Xử lý lật bàn, nhiều đích, đổi quân và hủy lựa chọn. |
| R2-P1-26 | “Thử lại” kết nối lại Live khi đến lượt Đỏ trong chế độ trực tuyến. Ưu tiên phục hồi tay máy khi cần. |
| R2-P2-1 đến R2-P2-4 | Xóa dữ liệu khuôn mặt cũ khi ảnh lỗi, bỏ mẫu không hữu hạn, tránh hiệu chuẩn từ nét buồn kéo dài và nhận diện đầu quay nghiêng. |
| R2-P2-5 đến R2-P2-7 | Xử lý biên điểm −90000, từ chối lưu Elo NaN và nhận diện “chan vcl”, “ez qua” là chán hoặc quá dễ. |
| R2-P2-8 đến R2-P2-11 | Cho phép thán từ “Aiza”, bỏ gói JSON sai cấu trúc, xử lý mẫu PCM lẻ byte và bỏ dữ liệu cảnh mô phỏng hỏng. |
| R2-P2-12, R2-P2-13 | Ngăn tạo câu đố sau khi kết thúc ván, giải thích đúng khi yêu cầu hoàn tác sau chiếu bí. |
| R2-P2-14 | Tách tạm dừng khỏi đố cờ, giải thích giới hạn cung và Tướng đi chéo. Bổ sung viết tắt, vai trò, hỏi người thắng, hỏi tiếp về nước sai và tóm tắt trung cuộc. |

Các ca bổ sung kiểm tra thứ tự thời gian của mẫu cảm xúc, nhãn bất ngờ, lời mời hết hạn, bản chép lời toàn khoảng trắng, quỹ đạo có khoảng cách bằng 0, thông báo hoàn tác ở chế độ 2D và giải thích nước bấm sai. Phân tích cảm xúc bằng văn bản dùng tối đa 300 ký tự, cùng giới hạn với ô nhập lệnh.

## Đối chiếu bộ kiểm tra ngoài kho mã

Các số sau tách riêng khỏi pytest. Kịch bản ngoài dự án dùng để đối chiếu và không phải thành phần cần cài đặt.

| Nhóm | Kết quả và điều kiện |
| --- | --- |
| Hội thoại | 144/144 với bộ gốc |
| Sáu kịch bản người chơi | 61/68 với bộ gốc, 68/68 khi gọi `View.click` hiện tại, hoàn tác giữa các ví dụ cùng dùng H3 và cập nhật kỳ vọng về tạm dừng, mất camera |
| Vòng đời | 19/20 với bộ gốc, 20/20 khi pyffish tính lịch sử từ đúng thế FEN dựng sẵn |
| Live và âm thanh | 6/6 khi phiên giả kết thúc sau một lần thử quá hạn. Phiên giả gốc phát lặp cùng yêu cầu nên vòng nhận không thoát |
| Cảm xúc và Elo | 36/39. Bộ ngoài đòi điểm 50 khi toàn bộ mẫu hỏng, mốc sau 40 nước tối đa 700 cho người mới và tối thiểu 1900 cho người giỏi, cùng mức dễ cao hơn 900 cho người chơi 2200. Kết quả lần lượt là `None`, 750 và 1891, mức dễ 900. Giữ quy ước hiện tại |

Khi camera mất tín hiệu, trạng thái hiện diện trở về chưa rõ. Nếu còn dữ liệu nhịp chơi, nguồn cảm xúc có thể chuyển từ `multimodal` sang `pacing`. Trong ca mất camera này, điều chỉnh Elo thực tế bằng 0.

## Chạy lại

Làm theo [hướng dẫn chuẩn bị môi trường và biên dịch](kiem-tra-hri.md#chạy-lại). Dùng màn hình đồ họa cho bài lật bàn Tk. Trong terminal kiểm thử, vô hiệu hóa việc mở phiên Live thật rồi chạy từ thư mục gốc.

```bash
export HRI_LIVE_SCRIPT=/dev/null PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
.hri-face-voice/venv/bin/python -m pytest -q src
```

Để chạy riêng các ca vòng 2, dùng cùng môi trường.

```bash
.hri-face-voice/venv/bin/python -m pytest -q \
  src/hri_xiangqi/test/test_round2*.py \
  src/hri_live_voice/test/test_playback.py \
  src/hri_live_voice/test/test_live_turns.py
```

Các ca `test_journey_*` trong [test_round2.py](../test/test_round2.py) kiểm tra chọn quân kèm lời nói, tiếng Việt không dấu, hỏi luật, kết thúc ván, gián đoạn và trò chuyện. Xem thêm [cảm xúc](../test/test_round2_affect.py), [điều khiển tay máy](../test/test_round2_arm.py), [âm thanh](../../hri_live_voice/test/test_playback.py) và [vòng đời Live](../../hri_live_voice/test/test_live_turns.py).

Đối với [Gazebo](../../hri_ur3e_sim/test/sim_smoke.py), mở hai terminal theo hướng dẫn vòng 1. Chạy mỗi dòng dưới đây trong terminal 2 với một thế giới mới ở terminal 1. Dừng thế giới sau mỗi lần thử.

```bash
python3 src/hri_ur3e_sim/test/sim_smoke.py
python3 src/hri_ur3e_sim/test/sim_smoke.py --inject-fault
python3 src/hri_ur3e_sim/test/sim_smoke.py --inject-timeout
```
