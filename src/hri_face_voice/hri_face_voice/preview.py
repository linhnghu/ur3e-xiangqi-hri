import cv2


class CameraPreview:
    def __init__(self, stop, publish_text, speech_enabled, gestures_enabled=False, face_only=False):
        try:
            import tkinter as tk
        except ImportError as exc:
            raise RuntimeError('Camera preview needs python3-tk') from exc
        try:
            self.window = tk.Tk()
        except tk.TclError as exc:
            raise RuntimeError('Run the camera preview from a desktop terminal') from exc
        self.window.title('Mây  ·  Camera biểu cảm' if face_only else 'HRI Webcam')
        self.window.protocol('WM_DELETE_WINDOW', stop)
        self.image_panel = tk.Label(self.window, text='Đang chờ webcam…')
        self.image_panel.pack()
        self.status = tk.Label(self.window, text='')
        self.status.pack(pady=5)
        self.gesture_status = None
        if gestures_enabled:
            self.gesture_status = tk.Label(self.window, text='Hai tay: Đang chờ webcam…')
            self.gesture_status.pack()
        self.photo_image = tk.PhotoImage
        self.photo = None
        self.last_sample = None
        self.last_transcript = ''
        self.face_only = face_only
        if face_only:
            self.window.minsize(420, 120)
            return
        self.publish_text = publish_text
        self.transcript = tk.Label(
            self.window,
            text='Giọng nói: Đang chờ câu nói…' if speech_enabled else 'Giọng nói: Tắt',
            wraplength=620, justify='left', anchor='w',
        )
        self.transcript.pack(fill='x', padx=10, pady=4)

        form = tk.Frame(self.window)
        form.pack(fill='x', padx=10, pady=(4, 10))
        tk.Label(form, text='Nhập văn bản').pack(side='left', padx=(0, 8))
        self.text_entry = tk.Entry(form)
        self.text_entry.pack(side='left', fill='x', expand=True, padx=(0, 8))
        self.text_entry.bind('<Return>', lambda _event: self.send_text())
        self.send_button = tk.Button(form, text='Gửi', command=self.send_text)
        self.send_button.pack(side='left')
        self.send_status = tk.Label(self.window, text='', anchor='w')
        self.send_status.pack(fill='x', padx=10)

    def send_text(self):
        if self.publish_text(self.text_entry.get()):
            self.text_entry.delete(0, 'end')
            self.send_status.configure(text='Đã phát lên /hri/text')
        else:
            self.send_status.configure(text='Nhập văn bản trước khi gửi')

    def update(self, sample, transcript):
        if sample is not None and sample is not self.last_sample:
            self.last_sample = sample
            frame, label, two_palms, hands = sample
            names = {
                'vui': 'Vui',
                'ngac_nhien': 'Hào hứng',
                'tap_trung': 'Tập trung',
                'binh_thuong': 'Bình thường',
                'lo_lang': 'Lo lắng',
                'cang_thang': 'Căng thẳng',
                'buon': 'Buồn',
                'met_moi': 'Mệt mỏi',
                'mat_tap_trung': 'Mất tập trung',
                'khong_ro': 'Chưa rõ',
            }
            self.status.configure(text='Biểu cảm  ·  ' + names.get(label, label))
            if self.gesture_status is not None:
                if frame is None:
                    gesture_text = 'Hai tay: Không có ảnh webcam'
                elif two_palms:
                    gesture_text = 'Hai tay: Đã nhận hai bàn tay xòe'
                elif hands == 2:
                    gesture_text = 'Hai tay: 2/2 tay. Hãy xòe cả hai lòng bàn tay'
                else:
                    gesture_text = f'Hai tay: Thấy {hands}/2 tay trong khung hình'
                self.gesture_status.configure(
                    text=gesture_text, foreground='#167044' if two_palms else '#555555',
                )
            if frame is None:
                self.image_panel.configure(image='', text='Đang kết nối lại webcam…')
                self.photo = None
            else:
                height, width = frame.shape[:2]
                if width > 640:
                    frame = cv2.resize(frame, (640, max(1, round(height * 640 / width))))
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                height, width = rgb.shape[:2]
                ppm = f'P6\n{width} {height}\n255\n'.encode() + rgb.tobytes()
                self.photo = self.photo_image(data=ppm, format='PPM')
                self.image_panel.configure(image=self.photo, text='')
        if not self.face_only and transcript != self.last_transcript:
            self.last_transcript = transcript
            self.transcript.configure(text=f'Giọng nói: {transcript}')
        self.window.update()

    def close(self):
        self.window.destroy()
