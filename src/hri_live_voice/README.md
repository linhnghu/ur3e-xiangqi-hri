# `hri_live_voice` — Hội thoại Gemini 4 Live, Khử vọng & Prosody cục bộ

Package cung cấp lớp âm thanh, hội thoại thời gian thực và tiện ích xử lý tiếng Việt dùng cho hệ thống Cờ tướng cùng Mây.

## Thành phần chính

- **`hri_live_voice/live_session.py`**: Quản lý tiến trình con Gemini 4 Live qua pipe JSON, điều phối lượt nói (turn-taking), ngắt lời (barge-in) và tương quan yêu cầu.
- **`hri_live_voice/playback.py`**:
  - `PlaybackGuard`: Khử vọng âm học lớp hai ngay trên luồng PCM 16 kHz.
  - `ProsodyTracker`: Trích xuất cục bộ năng lượng RMS, nhịp nói và ZCR tự chuẩn hóa theo người nói sau 2 câu đầu để gắn nhãn `hao_hung` / `binh_thuong` / `tram`.
- **`hri_live_voice/player.py`**: Chuẩn hóa tiếng Việt, nhận diện lệnh/tự báo cảm xúc cơ bản và lớp nền `ExpressionWindow`.
- **`hri_live_voice/gemini_key.py`**: Đọc/lưu khóa Google Gemini trong Ubuntu Secret Service (keyring) với fallback biến môi trường `GEMINI_API_KEY`.
- **`scripts/`**: `run_gemini_live.bash`, `gemini_live_worker.py`, `live_controller.py`.
- **`test/test_playback.py`**: Kiểm thử hồi quy `PlaybackGuard` bằng PCM tổng hợp.
