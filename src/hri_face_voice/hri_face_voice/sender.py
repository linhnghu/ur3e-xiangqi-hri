from array import array
from contextlib import closing
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue, SimpleQueue
import select
import subprocess
from time import monotonic
from threading import Event, Thread

import cv2
import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from std_msgs.msg import Bool, String, UInt8MultiArray

from .camera import frames
from .face import ExpressionClassifier, StableExpression, UNKNOWN
from .speech import (
    AUDIO_BYTES, DEFAULT_ENERGY_THRESHOLD, SAMPLE_RATE, UtteranceBuffer, VietnameseSpeech,
    is_clipping,
)


class Sender(Node):
    def __init__(self):
        super().__init__('hri_face_voice_sender')
        self.declare_parameter('model_dir', str(Path.cwd() / '.hri-face-voice/models'))
        self.declare_parameter('camera_index', 0)
        self.declare_parameter('mic_source', '')
        self.declare_parameter('min_confidence', 0.50)
        self.declare_parameter('preview', False)
        self.declare_parameter('face_preview', False)
        self.declare_parameter('surrender_gesture', False)
        self.speech_enabled = self.declare_parameter('speech', True).value
        self.pcm_enabled = self.declare_parameter('publish_pcm', False).value
        self.declare_parameter('speech_energy_threshold', DEFAULT_ENERGY_THRESHOLD)
        self.declare_parameter('speech_hotwords', '')
        self.face_pub = self.create_publisher(String, '/hri/expression', 1)
        self.detail_pub = self.create_publisher(String, '/hri/expression_detail', 1)
        self.action_pub = None
        if self.get_parameter('surrender_gesture').value:
            self.action_pub = self.create_publisher(String, '/hri/action', 10)
        self.text_pub = self.create_publisher(String, '/hri/text', 10)
        self.audio_pub = None
        if self.pcm_enabled:
            audio_qos = QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT)
            self.audio_pub = self.create_publisher(UInt8MultiArray, '/hri/voice_pcm', audio_qos)
        self.stop = Event()
        self.failed = False
        self.workers = []
        self.latest_frame = None
        self.transcript = ''
        self.conversation = self.declare_parameter('conversation', False).value
        self.quiet_until = 0
        if self.conversation:
            self.create_subscription(Bool, '/caro/b/speaking', self.on_speaking, 1)
        self.utterances = Queue(maxsize=2 if self.conversation else 1)
        self.speech_results = SimpleQueue()

    def start(self):
        confidence = self.get_parameter('min_confidence').value
        if not 0.0 <= confidence <= 1.0:
            raise ValueError('min_confidence must be between 0 and 1')
        cv2.setNumThreads(2)
        model_dir = Path(self.get_parameter('model_dir').value).expanduser()
        self.classifier = ExpressionClassifier(model_dir, confidence)
        captures = [('camera', self.capture_camera)]
        if self.speech_enabled:
            threshold = self.get_parameter('speech_energy_threshold').value
            if not 0.0 < threshold < 32768.0:
                raise ValueError('speech_energy_threshold must be between 0 and 32768')
            self.recognizer = VietnameseSpeech(
                model_dir / 'faster-whisper-small', self.get_parameter('speech_hotwords').value,
            )
            self.buffer = UtteranceBuffer(threshold, silence_batches=4 if self.conversation else 5)
            captures.append(('speech recognition', self.recognize_speech))
        if self.pcm_enabled or self.speech_enabled:
            captures.append(('microphone', self.capture_audio))
        for name, run in captures:
            worker = Thread(target=self.run_capture, args=(name, run), daemon=True)
            worker.start()
            self.workers.append(worker)

    def run_capture(self, name, run):
        try:
            run()
        except (OSError, RuntimeError, cv2.error) as exc:
            if not self.stop.is_set():
                self.failed = True
                self.get_logger().error(f'{name}: {exc}')
                self.stop.set()

    def capture_camera(self):
        index = self.get_parameter('camera_index').value
        stable = StableExpression()
        detector = None
        try:
            if self.action_pub:
                from .surrender import SurrenderDetector
                detector = SurrenderDetector(
                    Path(self.get_parameter('model_dir').value) / 'gesture_recognizer.task')
            with closing(frames(index, self.stop, self.get_logger())) as stream:
                for frame in stream:
                    label = stable.update(self.classifier.classify(frame) if frame is not None else UNKNOWN)
                    surrender, two_palms, hands = False, False, 0
                    if detector is not None:
                        surrender, two_palms, hands = detector.update(frame, self.classifier.nose_y)
                    self.latest_frame = (frame, label, two_palms, hands)
                    self.face_pub.publish(String(data=label))
                    detail = dict(getattr(self.classifier, 'last_detail', {}) or {})
                    if detail:
                        detail.pop('probs', None)
                        detail['label'] = label
                        self.detail_pub.publish(String(data=json.dumps(detail, ensure_ascii=False)))
                    if surrender:
                        self.action_pub.publish(String(data='dau_hang'))
        finally:
            if detector is not None:
                detector.close()
            if hasattr(self.classifier, 'close'):
                self.classifier.close()

    def capture_audio(self):
        command = [
            'parecord', '--raw', '--format=s16le', f'--rate={SAMPLE_RATE}', '--channels=1',
            '--latency-msec=80', '--process-time-msec=40',
        ]
        source = self.get_parameter('mic_source').value
        if source:
            command.append(f'--device={source}')

        with subprocess.Popen(command, stdout=subprocess.PIPE) as recorder:
            try:
                fd = recorder.stdout.fileno()
                block = bytearray()
                first_block = True
                while not self.stop.is_set():
                    if not select.select([fd], [], [], 0.2)[0]:
                        continue
                    data = os.read(fd, AUDIO_BYTES - len(block))
                    if not data:
                        raise RuntimeError('parecord stopped; check the selected microphone')
                    block.extend(data)
                    if len(block) == AUDIO_BYTES:
                        self.process_audio_block(bytes(block))
                        block.clear()
                        if first_block:
                            self.get_logger().info('Microphone is capturing 16 kHz mono audio')
                            first_block = False
            finally:
                if recorder.poll() is None:
                    recorder.terminate()
                    try:
                        recorder.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        recorder.kill()

    def on_speaking(self, message):
        # A lease prevents a crashed coordinator from leaving the mic permanently off.
        self.quiet_until = monotonic() + (1.5 if message.data else 0.35)

    def process_audio_block(self, block):
        if self.audio_pub is not None:
            self.audio_pub.publish(UInt8MultiArray(data=array('B', block)))
        if self.speech_enabled:
            if self.conversation and monotonic() < self.quiet_until:
                self.buffer.reset()
                return
            if is_clipping(block):
                self.get_logger().warning(
                    'Mic bị vỡ tiếng. Hãy giảm âm lượng đầu vào hoặc Internal Mic Boost.',
                    throttle_duration_sec=10.0,
                )
            utterance = self.buffer.add(block)
            if utterance is not None:
                try:
                    self.utterances.put_nowait(utterance)
                except Full:
                    self.get_logger().warning('Speech recognizer is busy; please repeat the sentence')

    def recognize_speech(self):
        while not self.stop.is_set():
            try:
                utterance = self.utterances.get(timeout=0.2)
            except Empty:
                continue
            result = self.recognizer.transcribe(utterance)
            if result and not self.stop.is_set():
                self.speech_results.put(result)

    def publish_text(self, text):
        text = text.strip()
        if not text:
            return False
        self.text_pub.publish(String(data=text))
        return True

    def publish_transcripts(self):
        while True:
            try:
                transcript = self.speech_results.get_nowait()
            except Empty:
                return
            if self.publish_text(transcript):
                self.transcript = transcript

    def close(self):
        self.stop.set()
        for worker in self.workers:
            worker.join(timeout=2.0)


def main():
    rclpy.init()
    node = Sender()
    preview = None
    try:
        face_only = node.get_parameter('face_preview').value
        if face_only or node.get_parameter('preview').value:
            from .preview import CameraPreview
            preview = CameraPreview(
                node.stop.set, node.publish_text, node.speech_enabled,
                gestures_enabled=node.action_pub is not None,
                face_only=face_only,
            )
        node.start()
        while rclpy.ok() and not node.stop.is_set():
            rclpy.spin_once(node, timeout_sec=0.03 if preview else 0.2)
            node.publish_transcripts()
            if preview:
                preview.update(node.latest_frame, node.transcript)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except (OSError, RuntimeError, ValueError, cv2.error) as exc:
        node.failed = True
        node.get_logger().error(str(exc))
    finally:
        node.close()
        if preview:
            preview.close()
        node.destroy_node()
        rclpy.try_shutdown()
    return int(node.failed)


if __name__ == '__main__':
    raise SystemExit(main())
