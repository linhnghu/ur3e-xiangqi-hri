"""Reject residual speaker feedback before Live voice activity detection."""

from collections import deque
from time import monotonic

import numpy as np


class PlaybackGuard:
    """Compare 40 ms of mic PCM with audio actually sent to the speaker.

    PulseAudio handles room acoustics. This second pass covers filter startup,
    a delayed speaker path, and systems where the Pulse filter isn't available.
    The reference is private to the Live session, never a system monitor.
    """

    RATE = 16000
    HISTORY = 2 * RATE
    TAIL = 0.55

    def __init__(self):
        self._reference = np.empty(0, dtype=np.float32)
        self._partial = b''
        self._until = 0.0
        self._match = None
        self._last_echo = None
        self._near_frames = 0
        self._near_until = 0.0

    def recent_echo(self):
        return self._last_echo is not None and monotonic() - self._last_echo < 1.2

    def stopped(self):
        """Discard queued, unplayed speech when pacat is interrupted."""
        now = monotonic()
        future = max(0, int((self._until - now) * self.RATE))
        if future:
            self._reference = self._reference[:-future]
        self._partial = b''
        self._until = min(self._until, now)

    def played(self, pcm):
        """Downsample mono 24 kHz playback to the 16 kHz capture clock."""
        now = monotonic()
        if now > self._until + self.TAIL:
            self._reference = np.empty(0, dtype=np.float32)
            self._partial = b''
            self._match = None
            self._near_frames = 0
        self._until = max(now, self._until) + len(pcm) / 48000
        data = self._partial + pcm
        end = len(data) // 6 * 6
        self._partial = data[end:]
        triplets = np.frombuffer(data[:end], dtype='<i2').astype(np.float32).reshape(-1, 3)
        reference = np.empty(2 * len(triplets), dtype=np.float32)
        reference[::2] = triplets[:, 0]
        reference[1::2] = (triplets[:, 1] + triplets[:, 2]) / 2
        self._reference = np.concatenate((self._reference, reference))[-self.HISTORY :]

    def filter_mic(self, pcm):
        now = monotonic()
        ahead = self._until - now
        if not pcm:
            return pcm
        if ahead < -self.TAIL:
            if self._reference.size:
                self._reference = np.empty(0, dtype=np.float32)
                self._partial = b''
                self._match = None
            return pcm
        mic = np.frombuffer(pcm, dtype='<i2').astype(np.float32)
        # Gemini sends bursts that can be over a second ahead of the speaker.
        # Don't match vowels against unrelated syllables still in the pipe.
        cursor = len(self._reference) - int(ahead * self.RATE)
        begin = max(0, cursor - int(self.TAIL * self.RATE))
        end = max(0, cursor + int(0.12 * self.RATE))
        ref = self._reference[begin:end]
        n = len(mic)
        if len(ref) < n:
            return pcm
        mic -= mic.mean()
        power = float(np.sum(mic * mic))
        if power < n * 40**2:
            self._near_frames = 0
            return bytes(len(pcm))

        # The actual latency includes Pulse buffering and the acoustic path.
        # Find the best match at any sample offset. Normalize each candidate
        # independently so quiet and loud echoes of the same audio both match.
        size = 1 << (len(ref) - 1).bit_length()
        corr = np.fft.irfft(np.fft.rfft(ref, size) * np.fft.rfft(mic, size).conj(), size)
        energy = np.empty(len(ref) + 1, dtype=np.float64)
        energy[0] = 0
        np.cumsum(ref * ref, dtype=np.float64, out=energy[1:])
        windows = np.maximum(energy[n:] - energy[:-n], n * 40**2)
        similarity = corr[: len(windows)] ** 2 / (power * windows)
        # A loud echo can approach the level of the playback. Unlike an
        # unrelated voice with a similar vowel, it follows the same delay
        # across successive frames. Allow for capture scheduling jitter.
        best = similarity.argmax()
        delay = (cursor - begin - best) / self.RATE
        tracking = self._match is not None and now - self._match[0] < 0.20
        follows = tracking and abs(delay - self._match[1]) < 0.025
        score = similarity[best]
        gain_squared = power / windows[best]
        # Two loud frames unrelated to the speaker indicate a user speaking
        # over the reply. Preserve syllables mixed with the remaining echo.
        # Similar vowels can correlate at an unrelated offset. A sudden
        # jump to a louder signal there is also evidence of another voice.
        shifted = tracking and not follows and score < 0.65**2 and gain_squared > 0.65**2
        near = power > n * 450**2 and (score < 0.4**2 or shifted)
        self._near_frames = self._near_frames + 1 if near else 0
        if self._near_frames >= 2:
            self._near_until = now + 0.32
        if not shifted and score >= 0.55**2 and gain_squared < 1.5**2:
            self._match = now, delay
        if (
            score >= 0.94**2
            or (score >= 0.60**2 and gain_squared < 0.5**2)
            or (follows and score >= 0.48**2 and gain_squared < 1.4**2)
        ):
            self._last_echo = now
            if now < self._near_until and score < 0.94**2:
                # Mic was centered for correlation. Center the matched speaker
                # samples too so subtraction doesn't add a DC step per frame.
                matched = ref[best : best + n]
                matched = matched - matched.mean()
                energy_matched = max(float(matched @ matched), n * 40**2)
                residual = mic - (corr[best] / energy_matched) * matched
                return np.clip(residual, -32768, 32767).astype('<i2').tobytes()
            return bytes(len(pcm))
        return pcm


class ProsodyTracker:
    """Lightweight local speaker-normalized prosody cues on 40 ms 16 kHz s16le frames."""

    SPEECH_RMS = 450.0
    MIN_SPEECH_FRAMES = 8
    END_SILENCE_FRAMES = 12
    MAX_UTTERANCE_FRAMES = 125

    def __init__(self):
        self._rms_baseline = deque(maxlen=12)
        self._zcr_baseline = deque(maxlen=12)
        self._reset_utterance()

    def _reset_utterance(self):
        self._active = False
        self._total_frames = 0
        self._speech_frames = 0
        self._silence_frames = 0
        self._speech_rms = []
        self._speech_zcr = []

    def feed(self, pcm: bytes):
        if not pcm or len(pcm) < 2:
            return None
        samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype='<i2').astype(np.float32)
        if samples.size < 2:
            return None
        samples -= float(samples.mean())
        rms = float(np.sqrt(np.mean(samples * samples)))
        zcr = float(np.mean((samples[:-1] >= 0.0) != (samples[1:] >= 0.0)))
        is_speech = rms >= self.SPEECH_RMS
        if not self._active:
            if not is_speech:
                return None
            self._active = True
        self._total_frames += 1
        if is_speech:
            self._speech_frames += 1
            self._silence_frames = 0
            self._speech_rms.append(rms)
            self._speech_zcr.append(zcr)
        else:
            self._silence_frames += 1
        if self._silence_frames < self.END_SILENCE_FRAMES and self._total_frames < self.MAX_UTTERANCE_FRAMES:
            return None
        if self._speech_frames < self.MIN_SPEECH_FRAMES:
            self._reset_utterance()
            return None
        mean_rms = float(np.mean(self._speech_rms))
        rms_std = float(np.std(self._speech_rms))
        mean_zcr = float(np.mean(self._speech_zcr))
        active_ratio = self._speech_frames / max(1, self._total_frames)
        calibrated = len(self._rms_baseline) >= 2
        if not calibrated:
            energy_ratio = 1.0
            score = 55
            tag = 'binh_thuong'
        else:
            base_rms = max(150.0, float(np.median(self._rms_baseline)))
            base_zcr = max(0.02, float(np.median(self._zcr_baseline)))
            energy_ratio = mean_rms / base_rms
            zcr_ratio = mean_zcr / base_zcr
            expressiveness = rms_std / max(100.0, mean_rms)
            raw_score = (
                50.0
                + max(-22.0, min(22.0, (energy_ratio - 1.0) * 35.0))
                + max(-15.0, min(15.0, (active_ratio - 0.65) * 40.0))
                + max(-13.0, min(13.0, (zcr_ratio - 1.0) * 18.0 + (expressiveness - 0.35) * 20.0))
            )
            score = int(round(max(0.0, min(100.0, raw_score))))
            tag = 'hao_hung' if score >= 65 else 'tram' if score <= 35 else 'binh_thuong'
        self._rms_baseline.append(mean_rms)
        self._zcr_baseline.append(mean_zcr)
        self._reset_utterance()
        return {
            'score': score,
            'tag': tag,
            'energy_ratio': round(energy_ratio, 2),
            'active_ratio': round(active_ratio, 2),
            'calibrated': calibrated,
        }
