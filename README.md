# Cờ tướng — Tương tác Người – Robot (HRI) trên Tay máy UR3e

Hệ thống robot đồng hành chơi **cờ tướng 9×10** chạy trên **ROS 2 Humble**, **Gazebo Fortress**, **Gemini 4 Live**, nhận diện cảm xúc đa kênh **cục bộ** và **tay máy UR3e 6 bậc tự do (đầu hút đơn)**.
Mục tiêu trọng tâm là tạo trải nghiệm **tương tác Người – Robot tự nhiên, an toàn và giữ người chơi trong trạng thái hào hứng (Flow)** — kết hợp giao tiếp giọng nói song công, cảm nhận đa kênh 4 nguồn, điều chỉnh nhịp chơi thích nghi và điều khiển tay máy vòng kín.

```bash
cd ~/ur3_final_project
bash choi_co_tuong.bash
```

Bạn cầm **Đỏ** đi trước, **Mây** (robot UR3e) cầm **Đen**. Toàn bộ node ROS 2 chạy cục bộ trên `localhost` (`ROS_DOMAIN_ID=154`). Đóng cửa sổ trò chơi để ngắt Live, chờ tay máy thả quân đang giữ (nếu có) và tắt mô phỏng an toàn.

![Mây đi Xe A10 ăn lại Pháo đỏ ở B10](src/hri_xiangqi/docs/co-tuong.png)

---

## Kiến trúc Tương tác Người – Robot

```mermaid
flowchart LR
    subgraph P["1. Cảm nhận đa kênh (cục bộ)"]
        CAM["Webcam\nYuNet + MobileFaceNet 7 lớp\nBaseline + hướng nhìn"]
        MIC["Micro 16 kHz\nPulseAudio AEC + PlaybackGuard\nProsodyTracker"]
        CTX["Lời nói & Nhịp chơi\nspeech_sentiment()\nThời gian suy nghĩ + hành vi"]
    end

    subgraph A["2. Hợp nhất & Thích ứng Flow"]
        FUSE["MoodWindow\nTrọng số động 4 kênh"]
        ADAPT["adapt() & Match\nElo mục tiêu ±180/lượt\nGiọng điệu & lời mời"]
    end

    subgraph D["3. Hội thoại & Vai trò xã hội"]
        NLP["speech.py + dialogue.py\nLệnh Việt, sửa lỗi luật,\nđố cờ, ký ức phiên"]
        LIVE["Gemini 4 Live\nvi-VN · Aoede · VAD 650 ms\nChọn nước Đen từ top-K"]
    end

    subgraph R["4. Điều khiển tay máy UR3e"]
        ENG["Fairy-Stockfish + pyffish\nLuật cờ & phân tích thế"]
        ARM["SimArm / UrDriverArm\nIK 6-DOF + quỹ đạo bậc 5\nFollowJointTrajectory"]
        GZ["Gazebo Fortress\nPlugin suction.cpp\n32 quân + BoardVision"]
    end

    CAM --> FUSE
    MIC --> FUSE
    MIC --> LIVE
    CTX --> FUSE
    FUSE --> ADAPT
    ADAPT --> LIVE
    ADAPT --> ENG
    NLP <--> LIVE
    LIVE --> ENG
    ENG --> ARM
    ARM <--> GZ
```

---

## Giao tiếp tự nhiên hai chiều (Spoken & Text HRI)

- **Hội thoại song công với `Gemini 4 Live`**: nói tiếng Việt tự nhiên (`vi-VN`, giọng `Aoede`, VAD `650 ms`), hỗ trợ **nói chen (barge-in)**, nén ngữ cảnh (`context_window_compression`) và tự nối lại phiên (`session_resumption`). Bạn có thể gõ trực tiếp hoặc nhấn **Ctrl+Enter** để chỉ trò chuyện mà không gửi lệnh bàn cờ.
- **Lọc vọng hai lớp**: `PulseAudio WebRTC AEC` kết hợp `PlaybackGuard` (`playback.py`) và bộ lọc lặp tiếng vọng `1,6 giây` giúp Mây không tự nhận lại câu vừa phát ra loa thành lệnh đi cờ.
- **Ba vai trò xã hội & ký ức qua phiên**: đổi phong cách tương tác bất kỳ lúc nào (`friend`, `coach`, `rival`). Tên người chơi, khai cuộc gần nhất, số câu đố giải đúng và thống kê thắng/hòa/thua được lưu cục bộ trong `profile.json` để Mây chào lại đúng ngữ cảnh ở lần chơi sau.
- **Sửa lỗi tin cậy (Trust Repair)**: khi người chơi đọc nước không hợp lệ, `explain_illegal()` giải thích cụ thể nguyên nhân (Mã bị cản chân, Pháo thiếu ngòi, Tượng không qua sông, Tốt chưa qua sông, lộ mặt Tướng/đang bị chiếu…) thay vì chỉ báo lỗi chung chung.
- **Học qua câu đố tương tác (`"Đố mình"`)**: Mây khoanh quân trên bàn cờ, đặt câu hỏi trực quan, cung cấp manh mối dần dần và chấm điểm câu trả lời ngay trên giao diện.

![Mây đặt câu đố về Pháo B3 và gợi ý về quân làm ngòi ở B8](src/hri_xiangqi/docs/do-minh.png)

### Các mẫu câu giao tiếp tiếng Việt tiêu biểu

| Nói hoặc gõ | Hành vi tương tác |
|---|---|
| `Pháo 2 bình 5` / `Mã 2 tiến 3` | Ký hiệu cờ tướng truyền thống (`H3 → E3`, `H1 → G3`) |
| `Tiền Xe bình 5` / `Hậu Xe tiến 1` | Phân biệt quân trùng lộ (`Xe trước / Xe sau`) |
| `Đưa Pháo vào giữa giúp mình` | Hỏi làm rõ khi còn 2 Pháo hợp lệ; trả lời `Bên phải nhé` để chốt |
| `Chuyển Pháo từ B3 sang B10` / `E4 E5` | Lệnh theo tọa độ `A–I × 1–10` |
| `Bạn nghĩ sao về H3 sang E3?` | Chỉ thảo luận chiến thuật, không tự đi quân |
| `Vậy đi nước đó đi` / `Vì sao?` | Hiểu ngữ cảnh nước vừa bàn/gợi ý (hiệu lực 45 s cùng thế cờ) |
| `Vừa rồi mình đi gì?` / `Bạn vừa đi ô nào?` | Nhắc lại nước đi đã xác nhận trên bàn |
| `Robot đang làm gì?` / `Tổng kết ván` | Báo cáo trạng thái tay máy và diễn biến ván đấu |
| `Đố mình` / `Gợi ý` / `Đáp án` / `Thôi đố` | Chế độ câu đố cờ tướng trực quan trên bàn |
| `Hoàn tác` / `Đi nhầm rồi` | Tay máy trả lại lượt vừa rồi (cả Đen và Đỏ nếu đã đi) |
| `Làm huấn luyện viên nhé` / `Chơi kịch tính đi` / `Nói chuyện bình thường thôi` | Chuyển đổi vai trò xã hội (`coach` / `rival` / `friend`) |
| `Tắt loa đi` / `Bật lại loa` / `Ít nói thôi` | Kiểm soát âm thanh và mức chủ động nói (mic vẫn nghe lệnh bật lại) |
| `Mình đang mệt` / `Mình đang vui` / `Mình đang buồn` / `Mình đang chán` | Tự khai cảm xúc — được ưu tiên tuyệt đối trong lượt |
| `Nhường mình chút` / `Chơi hết sức` / `Tự động` | Chuyển chế độ độ khó thủ công hoặc tự thích nghi |
| `Đầu hàng` / `Dọn bàn` / `Chơi lại từ đầu` / `Đầu hàng rồi dọn bàn đi` | Chấp nhận đầu hàng, dọn bàn/ván mới cả giữa ván hoặc gộp hai bước |

---

## Nhận diện cảm xúc đa kênh (4 kênh) & Thích ứng trạng thái Flow

Để giữ người chơi luôn thoải mái và hứng thú thay vì chỉ dựa vào một nhãn khuôn mặt rời rạc, `MoodWindow` (`adaptation.py`) hợp nhất **4 kênh cục bộ** và tự **chuẩn hóa lại trọng số động** khi bất kỳ kênh nào tạm thiếu (ví dụ không có webcam hoặc người chơi im lặng):

| Kênh | Trọng số chuẩn | Tín hiệu & kỹ thuật xử lý |
|---|---|---|
| **1. Khuôn mặt & hướng nhìn** (`face.py`) | `40%` | YuNet + MobileFaceNet **7 lớp**, khai thác cả `angry → cang_thang` và `surprise → ngac_nhien` cùng `vui`/`binh_thuong`/`buon`. Tích hợp `BaselineCalibrator` (18 khung nghỉ đầu tiên để bù độ lệch tự nhiên từng người), bộ lọc nhíu mày/cúi nhìn tập trung và `head_pose_engaged()` phát hiện `mat_tap_trung`. |
| **2. Nội dung lời nói** (`adaptation.py`, `speech.py`) | `35%` | `speech_sentiment()` chấm điểm biểu cảm tiếng Việt (cười/hào hứng vs. bí/mất quân/mệt/chán; bỏ qua lệnh đi cờ trung tính và câu hỏi về Mây). Lời tự báo (`mood_report()`) luôn có **ưu tiên cao nhất** trong 90 giây hoặc đến hết lượt. |
| **3. Giọng điệu cục bộ** (`playback.py`) | `15%` | `ProsodyTracker` chạy hoàn toàn bằng `numpy` trên frame PCM 16 kHz 40 ms (năng lượng RMS, tỉ lệ nói liên tục, ZCR), tự chuẩn hóa theo chính người nói sau 2 câu đầu → gắn nhãn `hao_hung` / `binh_thuong` / `tram`. Đã chặn frame vọng loa. |
| **4. Thời gian suy nghĩ & hành vi** (`adaptation.py`, `match.py`) | `10%` | So sánh thời gian nghĩ thực tế với tốc độ nền cá nhân (`think_times`), kết hợp độ khó thế cờ (`challenge_elo`), độ chuẩn nước đi (`loss_cp`), trạng thái chiếu/lực lượng và chuỗi hành vi (`undo`, `hint`, `quiz_solved`):<br>• **Chậm + thế khó / nước chuẩn** → **Flow** (tích cực, không trừ điểm)<br>• **Chậm + bí / bị chiếu / sai sót / hỏi gợi ý** → **Căng thẳng**<br>• **Nhanh + đi ẩu (`fast_blunder`) / quay đi** → **Chán / Êm** |

### Năm trạng thái cảm xúc & phản hồi HRI đồng bộ

| Trạng thái (`affect_state`) | Độ khó Mây (`opponent_elo`) | Giọng điệu (`Match.tone()`) | Nhịp chủ động (`nudge_delay()` / lời mời) |
|---|---|---|---|
| `flow` (Hào hứng / Flow) | Tăng mượt theo điểm cảm xúc (giới hạn `±180`/lượt) | Vui vẻ, thân thiện, có thể đùa nhẹ duyên dáng | Giữ nhịp tự nhiên theo `think_times` |
| `frustrated` (Căng thẳng) | Giảm mượt để giảm áp lực (giới hạn `±180`/lượt) | Ấm áp, kiên nhẫn, động viên, tránh chọc ghẹo | Nhẹ nhàng mời **gợi ý** (`hint`) mở đường |
| `bored` (Chán / Êm) | Khi điểm trung tính, đẩy nhẹ `+100` Elo để tăng kịch tính | Hoạt bát, pha chút hóm hỉnh, khơi gợi thế cờ | Chủ động rủ chơi **câu đố cờ** (`quiz`) |
| `tired` (Mệt mỏi) | Nới tối thiểu `-120` Elo khi điểm `< 45` | Êm dịu, ngắn gọn, không giục | Giãn thời gian chờ nhắc (`×1,35`, tối đa `95 s`) |
| `balanced` (Cân bằng) | Bám sát ước lượng Elo nội bộ của người chơi | Tự nhiên, gần gũi theo vai trò đã chọn | Hỏi gợi ý tối đa 1 lần mỗi lượt khi im lặng lâu |

### Quyền riêng tư & Minh bạch (`--debug`)

- Giao diện bàn cờ và lời thoại **luôn ẩn `Elo`, `loss_cp` và điểm cảm xúc** để tránh gây áp lực tâm lý cho người chơi.
- **Webcam và `ProsodyTracker` xử lý 100% tại máy** — không gửi hình ảnh webcam hay đặc trưng giọng cục bộ lên đám mây. Khi bật Gemini Live, chỉ luồng âm thanh mic/văn bản và ngữ cảnh ván đấu được gửi tới Google; tắt bằng `--no-sensors` hoặc `--offline`.
- Bật `--debug` để mở cửa sổ giám sát riêng hiển thị ước lượng **Elo nội bộ (600–2600)**, **biểu đồ 4 kênh cảm xúc kèm trọng số động**, huy hiệu trạng thái Flow và lịch sử 5 lượt gần nhất (kèm log `[Debug]` JSON trên terminal).

![Cửa sổ Debug sau năm lượt với nhãn biểu cảm giả lập](src/hri_xiangqi/docs/debug-elo.png)

---

## Điều khiển tay máy UR3e & Mô phỏng Gazebo Fortress

Phần điều khiển robot được tách biệt qua lớp trừu tượng `ArmBackend` ([arm.py](src/hri_ur3e_sim/hri_ur3e_sim/arm.py)) với hai driver: **`SimArm`** (Gazebo Fortress, đang chạy mặc định) và **`UrDriverArm`** (khung kết nối `ur_robot_driver` + `ur_msgs/srv/SetIO` cho phần cứng UR3e thật).

![Mô phỏng UR3e cùng bàn 9×10 và hai khay quân](src/hri_xiangqi/docs/ur3e.png)

[Ảnh cận cảnh đầu hút](src/hri_xiangqi/docs/dau-hut.png) · [Tổng quan `hri_ur3e_sim`](src/hri_ur3e_sim/README.md) · [Động học & Quỹ đạo (`layout.py`)](src/hri_ur3e_sim/hri_ur3e_sim/layout.py) · [Driver tay máy (`arm.py`)](src/hri_ur3e_sim/hri_ur3e_sim/arm.py) · [Mô hình URDF/SDF (`model.py`)](src/hri_ur3e_sim/hri_ur3e_sim/model.py) · [Plugin hút C++ (`suction.cpp`)](src/hri_ur3e_sim/sim/suction.cpp) · [Thị giác bàn cờ (`vision.py`)](src/hri_ur3e_sim/hri_ur3e_sim/vision.py)

### 1. Động học ngược 6-DOF & Quỹ đạo mượt (`layout.py`)
- **Nghiệm giải tích đóng (`joints()`)** cho UR3e theo cấu hình DH chuẩn (`a=0.24355 m`, `b=0.21320 m`, `d4=0.13105 m`, `wrist2=0.08535 m`, `wrist3=0.09210 m`, `shoulder_z=0.15185 m`, `tool=0.122 m`), giữ đầu hút thẳng đứng (cấu hình elbow-up) và kiểm tra chặt giới hạn không gian làm việc (`x ∈ [0.220, 0.436] m`, `|y| ≤ 0.230 m`).
- **Quỹ đạo bậc 5 có bo góc mượt (`trajectory_profile()`)**: dùng đường cong Bezier bậc 2 ở độ cao an toàn `CLEAR` (`TOUCH + 0.054 m`), lấy trực tiếp góc khớp thực tế từ `/joint_states` làm điểm bắt đầu để không giật khớp khi nối lệnh.
- **Tự co giãn thời gian theo giới hạn khớp**: chạy trực tiếp qua `FollowJointTrajectory` mà không cần mở MoveIt riêng; hỗ trợ 5 mức tốc độ dòng lệnh `--speed=0.5|0.75|1|1.25|1.5` (mặc định `1.25×`).

### 2. Điều khiển vòng kín, Đầu hút & Trình tự gắp an toàn (`arm.py`, `suction.cpp`, `controllers.yaml`)
- Bộ điều khiển `joint_trajectory_controller` (`update_rate: 500 Hz`, `state_publish_rate: 50 Hz`, giao diện `position` với phản hồi `position`/`velocity`).
- Plugin Gazebo C++ `suction.cpp` nhận lệnh `/xiangqi/suction`, tạo ràng buộc cố định khi đầu hút thẳng đứng và áp sát tâm mặt trên quân (không mô phỏng áp suất khí); mỗi quân trong 32 quân có ID và vị trí riêng.
- **Cơ chế ăn quân & xếp bàn an toàn**: khi ăn quân, tay máy luôn cất quân bị bắt vào đúng ô khay (`@A1`…`@I10`) trước rồi mới chuyển quân đi; hỗ trợ `Hoàn tác` trả ngược từng bước và `Ván mới` xếp lại đủ 32 quân.
- **Thử gắp lại (`MAX_GRASP_ATTEMPTS = 2`)** nếu hụt quân ở lần tiếp cận đầu tiên.

### 3. Xác minh 32 quân, Thị giác bàn cờ & Phục hồi lỗi (`vision.py`, `arm.py`)
- **Kiểm tra trạng thái thực tế**: sau mỗi lần thả quân, `verified()` đối chiếu đủ 32 quân qua `/xiangqi/scene` (sai số `< 1.6 mm`, độ thẳng đứng `> 0.996`) trong **3 khung liên tiếp** trước khi xác nhận lượt chơi.
- **Camera bàn cờ trên cao (`/xiangqi/camera`)**: `BoardVision` hỗ trợ hiệu chuẩn homography (`fit_homography()`), phát hiện che khuất khi tay máy đi ngang qua bàn và đối chiếu màu/vị trí trên 90 giao điểm (cũng là kênh quan sát cho `UrDriverArm`).
- **Dừng & phục hồi an toàn**: khi đóng cửa sổ trong lúc đang gắp, ứng dụng chờ tay máy thả quân đang giữ rồi mới dừng; khi gặp lỗi tạm thời mà không giữ quân, `SimArm.recover()` xác minh lại toàn bàn qua lệnh `"Thử lại"`.
- Để xem cận cảnh đầu hút trong RViz khi tay máy nghỉ: mở cấu hình `src/hri_ur3e_sim/sim/tool.rviz`.
- Để chạy kiểm thử tay máy vật lý trên Gazebo headless: xem [sim_smoke.py](src/hri_ur3e_sim/test/sim_smoke.py).

---

## Chạy nhanh & Các chế độ

| Chế độ | Lệnh |
|---|---|
| Chơi đầy đủ với tay máy UR3e, mic, webcam & Gemini Live | `bash choi_co_tuong.bash` |
| Vừa chơi vừa xem webcam nhận diện + cửa sổ Debug 4 kênh | `bash choi_co_tuong.bash --preview --debug` |
| Kiểm tra riêng webcam & 7 lớp biểu cảm tại máy | `bash choi_co_tuong.bash --camera-only` |
| Chỉ bàn 2D & Gemini Live (không mở Gazebo) | `bash choi_co_tuong.bash --demo` |
| Bàn 2D + Debug + cục bộ (không mạng, không mic/webcam) | `bash choi_co_tuong.bash --demo --offline --debug` |
| Giữ độ khó Mây cố định ở Elo cụ thể | `bash choi_co_tuong.bash --elo=1600` |
| Tăng/giảm tốc độ tay máy UR3e (`0.5`–`1.5`) | `bash choi_co_tuong.bash --speed=1.5` |
| Tắt mic/webcam, chỉ gõ/bấm với UR3e & Gemini Live | `bash choi_co_tuong.bash --no-sensors` |
| Mở thêm giao diện Gazebo Fortress | `bash choi_co_tuong.bash --gazebo-gui` |
| Ẩn cửa sổ RViz | `bash choi_co_tuong.bash --no-rviz` |

---

## Cấu trúc kho mã nguồn (luồng Cờ tướng)

```text
.
├── choi_co_tuong.bash            # Điểm khởi chạy chính (ROS 2 + Gazebo + Webcam + GUI)
├── src/
│   ├── hri_xiangqi/              # Ứng dụng cờ tướng, HRI, cảm xúc 4 kênh & thích ứng Flow
│   │   ├── hri_xiangqi/
│   │   │   ├── app.py, view.py, debug.py
│   │   │   ├── match.py, dialogue.py, speech.py, coach.py
│   │   │   ├── adaptation.py     # MoodWindow 4 kênh, speech_sentiment(), adapt(), profile
│   │   │   └── game.py           # Fairy-Stockfish & pyffish
│   │   ├── docs/                 # Ảnh minh họa
│   │   ├── setup.bash            # Cài pyffish, Fairy-Stockfish & build plugin suction C++
│   │   └── test/                 # Unit tests (logic, HRI, cảm xúc đa kênh)
│   ├── hri_ur3e_sim/             # Điều khiển tay máy UR3e & mô phỏng Gazebo Fortress
│   │   ├── hri_ur3e_sim/         # arm.py, layout.py, model.py, vision.py, visual.py
│   │   ├── sim/                  # xiangqi.launch.py, suction.cpp, controllers.yaml, RViz
│   │   └── test/sim_smoke.py     # Kiểm thử vật lý gắp/ăn quân/hoàn tác 32 quân
│   ├── hri_live_voice/           # Hội thoại Gemini 4 Live, khử vọng AEC & ProsodyTracker
│   │   ├── hri_live_voice/       # live_session.py, playback.py, player.py, gemini_key.py
│   │   └── scripts/              # run_gemini_live.bash, gemini_live_worker.py, live_controller.py
│   └── hri_face_voice/           # Webcam cục bộ: YuNet + MobileFaceNet 7 lớp + Baseline + yaw
└── README.md
```

---

## Cài đặt trên Ubuntu 22.04

**Yêu cầu hệ thống**: ROS 2 Humble Desktop, Gazebo Fortress (`libignition-gazebo6-dev`, `ros-humble-ros-gz`, `ros-humble-ign-ros2-control`, `ros-humble-ros2-controllers`, `ros-humble-ur-description`), CMake, C++, Python 3.10, `python3-tk`, Pillow, `pip`, `venv`, `fonts-noto-cjk`, `pulseaudio-utils`, `python3-numpy`, Python GI và Secret Service (login keyring).

```bash
cd ~/ur3_final_project
bash src/hri_face_voice/scripts/setup.bash          # Cài venv & tải mô hình khuôn mặt cục bộ
python3 src/hri_live_voice/hri_live_voice/gemini_key.py         # Lưu khóa Gemini API vào keyring (hoặc GEMINI_API_KEY)
bash src/hri_live_voice/scripts/run_gemini_live.bash --check
bash choi_co_tuong.bash
```

- Lệnh `choi_co_tuong.bash` tự tải `pyffish==0.0.91`, `fairy-stockfish` và biên dịch `libxiangqi_suction.so` vào `.xiangqi/` ở lần chạy đầu.
- Nếu máy có nhiều webcam: chạy `ls -l /dev/v4l/by-id/*-video-index0` và chọn bằng `HRI_CAMERA_INDEX=0 bash choi_co_tuong.bash --camera-only`.

### Các ROS 2 topic chính

| Topic | Vai trò |
|---|---|
| `/xiangqi/state` | Trạng thái ván cờ, FEN, lượt, mức chơi (thêm `player_elo`, 4 kênh & `grade` khi `--debug`) |
| `/xiangqi/scene` | Tọa độ thực tế của 32 quân, đầu hút và trạng thái kẹp từ Gazebo |
| `/xiangqi/suction` | Lệnh đóng/mở van hút cho plugin C++ `suction.cpp` |
| `/joint_states` | Góc và vận tốc 6 khớp UR3e làm điểm xuất phát cho quỹ đạo tiếp theo |
| `/xiangqi/camera` | Ảnh RGB camera trên cao quan sát toàn bàn cờ |
| `/xiangqi/expression` | Nhãn biểu cảm khuôn mặt xử lý cục bộ (`vui`, `ngac_nhien`, `binh_thuong`, `cang_thang`, `buon`, `mat_tap_trung`, `khong_ro`) |

```bash
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=154 ROS_LOCALHOST_ONLY=1 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 topic echo --no-daemon --once --qos-reliability reliable --qos-durability transient_local \
  --full-length /xiangqi/state std_msgs/msg/String
```

---

## Kiểm thử & Chất lượng mã

```bash
cd ~/ur3_final_project
source /opt/ros/humble/setup.bash
bash src/hri_xiangqi/setup.bash
colcon build --base-paths src --packages-up-to hri_xiangqi --symlink-install
source install/local_setup.bash
export XQ_RUNTIME="$PWD/.xiangqi"
export PYTHONPATH="$XQ_RUNTIME/lib:$PYTHONPATH" PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONNOUSERSITE=1
.hri-face-voice/venv/bin/python -m pytest -q src/hri_xiangqi/test src/hri_live_voice/test src/hri_face_voice/test
```

Gợi ý kiểm tra thêm:
- Lint: `ruff check src/hri_xiangqi`
- Kiểm thử vật lý Gazebo headless: chạy `src/hri_ur3e_sim/test/sim_smoke.py` khi mô phỏng đang mở.
- Lưu ý: khi dùng **chế độ tay máy thật** (`UrDriverArm`), cần cài thêm `ros-humble-ur-msgs` và `ur_robot_driver` đồng thời cấu hình an toàn phần cứng riêng trước khi vận hành.

## Thành phần mã nguồn mở sử dụng

- [Fairy-Stockfish](https://github.com/fairy-stockfish/Fairy-Stockfish) & [pyffish](https://pypi.org/project/pyffish/0.0.91/) — luật cờ tướng và đánh giá thế cờ.
- OpenCV Zoo (`YuNet` + `MobileFaceNet`) — phát hiện khuôn mặt và phân loại 7 biểu cảm cục bộ.
- Google `google-genai` (`gemini-4-live`) — hội thoại giọng nói tiếng Việt thời gian thực.
- Universal Robots UR3e description & `ros2_control` — động học và mô phỏng tay máy trong Gazebo Fortress.

## Giấy phép

Phát hành theo [Apache License 2.0](LICENSE).
