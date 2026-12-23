# `hri_live_voice` — Hội thoại Gemini 4 Live, Khử vọng & Prosody cục bộ

Package cung cấp lớp âm thanh, hội thoại thời gian thực và tiện ích xử lý tiếng Việt dùng cho hệ thống Cờ tướng cùng Mây.

## Thành phần chính

- **`hri_live_voice/live_session.py`**: Quản lý tiến trình con Gemini 4 Live qua pipe JSON, điều phối lượt nói (turn-taking), ngắt lời (barge-in), gắn nhãn `actor` cho `react` và tương quan yêu cầu.
- **`hri_live_voice/playback.py`**:
  - `PlaybackGuard`: Khử vọng âm học lớp hai ngay trên luồng PCM 16 kHz.
  - `ProsodyTracker` v3: Trích xuất cục bộ bằng `numpy` thuần (không phụ thuộc `scipy`) với **chuẩn hóa Z-score cá nhân**, `log RMS`, **spectral centroid**, **F0 autocorrelation**, nhịp nói (`active_ratio`) và ZCR → xuất `score`, `arousal`, `confidence`, `f0_hz`, `spectral_centroid_hz` (`RAVDESS` 7 diễn viên: `78.8%` acc@50).
- **`hri_live_voice/player.py`**: Chuẩn hóa tiếng Việt, nhận diện lệnh/tự báo cảm xúc cơ bản và lớp nền `ExpressionWindow`.
- **`hri_live_voice/gemini_key.py`**: Đọc/lưu khóa Google Gemini trong Ubuntu Secret Service (keyring) với fallback biến môi trường `GEMINI_API_KEY`.
- **`scripts/`**: `run_gemini_live.bash`, `gemini_live_worker.py`, `live_controller.py` (chỉ dẫn phân biệt phe Đỏ/Đen bắt buộc, gắn nhãn `[HỆ THỐNG BÀN CỜ]` và khớp tiền tố `echo_chunk` có lọc từ đệm đầu `"Ừ,"`/`"Ok,"`).
- **`test/test_playback.py`**: Kiểm thử hồi quy `PlaybackGuard` bằng PCM tổng hợp.
