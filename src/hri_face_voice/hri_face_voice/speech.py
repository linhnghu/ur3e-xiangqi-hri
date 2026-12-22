from collections import deque
from pathlib import Path

import numpy as np


SAMPLE_RATE = 16000
AUDIO_BYTES = 1280  # 40 ms of mono, signed 16-bit little endian PCM.
# Four 40 ms packets are exactly five 512-sample Silero windows.
PACKETS_PER_BATCH = 4
WINDOWS_PER_BATCH = 5
DEFAULT_ENERGY_THRESHOLD = 40.0


def is_clipping(chunk):
    """Flag packets with at least 1% of samples near either PCM rail."""
    samples = np.frombuffer(chunk, dtype='<i2')
    return np.count_nonzero((samples >= 32760) | (samples <= -32760)) >= samples.size * 0.01


def prepare_audio(pcm):
    """Remove DC and raise quiet speech by at most 24 dB, without clipping."""
    samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32)
    samples -= samples.mean()
    peak = np.max(np.abs(samples))
    if peak > 0:
        samples *= min(16.0, 0.9 * 32768 / peak)
    return samples / 32768.0


class UtteranceBuffer:
    """Detect sentence boundaries before queuing audio for Whisper."""

    def __init__(self, energy_threshold=DEFAULT_ENERGY_THRESHOLD, *, vad=None, silence_batches=5):
        if vad is None:
            from faster_whisper.vad import get_vad_model
            vad = get_vad_model()
        self.vad = vad
        self.silence_batches = silence_batches
        self.energy_threshold = energy_threshold
        self.pending = bytearray()
        self.context = deque(maxlen=8)  # 1.28 s for Silero, including the latest batch.
        self.frames = []
        self.voiced = 0
        self.silent = 0

    def reset(self):
        self.context.clear()
        self.pending.clear()
        self.frames.clear()
        self.voiced = 0
        self.silent = 0

    def add(self, chunk):
        if len(chunk) != AUDIO_BYTES:
            raise ValueError(f'expected {AUDIO_BYTES} bytes of PCM')
        self.pending.extend(chunk)
        if len(self.pending) < PACKETS_PER_BATCH * AUDIO_BYTES:
            return None
        batch = bytes(self.pending)
        self.pending.clear()
        self.context.append(batch)

        # Only count new windows. The overlapping history gives Silero context
        # for weak syllables without repeatedly counting the same speech.
        voiced = 0
        if np.frombuffer(batch, dtype='<i2').std() >= self.energy_threshold:
            probabilities = self.vad(prepare_audio(b''.join(self.context)))
            threshold = 0.35 if self.frames else 0.5
            voiced = np.count_nonzero(probabilities[-WINDOWS_PER_BATCH:] >= threshold)

        if self.frames:
            self.frames.append(batch)
        elif voiced >= 2:
            self.frames = list(self.context)[-4:]  # Keep up to 480 ms before onset.
        else:
            return None
        self.voiced += voiced
        self.silent = 0 if voiced else self.silent + 1
        if self.silent < self.silence_batches and len(self.frames) < 75:
            return None

        # Retain 320 ms of trailing audio and reject sounds shorter than 160 ms.
        end = len(self.frames) - max(0, self.silent - 2)
        utterance = b''.join(self.frames[:end]) if self.voiced >= 5 else None
        self.reset()
        return utterance


class VietnameseSpeech:
    def __init__(self, model_dir: Path, hotwords=''):
        self.hotwords = hotwords.strip() or None
        if not model_dir.joinpath('model.bin').is_file():
            raise RuntimeError('Run src/hri_face_voice/scripts/setup.bash to install Whisper')
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError('Run src/hri_face_voice/scripts/setup.bash to install faster-whisper') from exc

        self.model = WhisperModel(
            str(model_dir), device='cpu', compute_type='int8', cpu_threads=2, local_files_only=True,
        )

    def transcribe(self, pcm):
        samples = prepare_audio(pcm)
        segments, _ = self.model.transcribe(
            samples, language='vi', beam_size=5, temperature=0,
            condition_on_previous_text=False, vad_filter=False, hotwords=self.hotwords,
        )
        return ' '.join(
            segment.text.strip() for segment in segments
            if segment.no_speech_prob < 0.6 and segment.avg_logprob >= -1.0
        ).strip()
