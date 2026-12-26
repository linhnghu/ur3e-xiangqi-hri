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
        # HISTORY limits past samples only. Future samples are still waiting in pacat.
        retain = self.HISTORY + int(max(0, self._until - now) * self.RATE)
        self._reference = np.concatenate((self._reference, reference))[-retain:]

    def filter_mic(self, pcm):
        now = monotonic()
        ahead = self._until - now
        if not pcm or len(pcm) % 2:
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


def _estimate_f0(samples: np.ndarray, rate: int = 16000) -> float | None:
    """Lightweight normalized autocorrelation pitch estimate in [75, 420] Hz."""
    n = samples.size
    min_lag = max(1, rate // 420)
    max_lag = min(n - 2, rate // 75)
    if max_lag <= min_lag:
        return None
    energy = float(np.dot(samples, samples))
    if energy <= 1e-4:
        return None
    size = 1 << (2 * n - 1).bit_length()
    spec = np.fft.rfft(samples, size)
    acf = np.fft.irfft(spec * spec.conj(), size)[: max_lag + 1]
    window = acf[min_lag : max_lag + 1]
    if window.size == 0:
        return None
    peak_idx = int(np.argmax(window))
    if float(window[peak_idx]) / energy < 0.55:
        return None
    return float(rate / (min_lag + peak_idx))


def _spectral_centroid(samples: np.ndarray, rate: int = 16000) -> float | None:
    """Pure-numpy spectral centroid (brightness / vocal effort) in [120, 4500] Hz."""
    n = samples.size
    if n < 64:
        return None
    windowed = samples * np.hanning(n).astype(np.float32)
    mag = np.abs(np.fft.rfft(windowed))
    freqs = np.fft.rfftfreq(n, d=1.0 / rate)
    mask = (freqs >= 120.0) & (freqs <= 4500.0)
    m_band = mag[mask]
    total = float(np.sum(m_band))
    if total <= 1e-4:
        return None
    return float(np.sum(freqs[mask] * m_band) / total)


class ProsodyTracker:
    """Lightweight local speaker-normalized prosody cues on 40 ms 16 kHz s16le frames."""

    SPEECH_RMS = 450.0
    MIN_SPEECH_FRAMES = 5
    END_SILENCE_FRAMES = 12
    MAX_UTTERANCE_FRAMES = 125

    def __init__(self):
        self._rms_baseline = deque(maxlen=12)
        self._log_rms_baseline = deque(maxlen=12)
        self._zcr_baseline = deque(maxlen=12)
        self._f0_baseline = deque(maxlen=12)
        self._centroid_baseline = deque(maxlen=12)
        self._cadence_baseline = deque(maxlen=12)
        self._expr_baseline = deque(maxlen=12)
        self._reset_utterance()

    def _reset_utterance(self):
        self._active = False
        self._total_frames = 0
        self._speech_frames = 0
        self._silence_frames = 0
        self._speech_rms = []
        self._speech_zcr = []
        self._speech_f0 = []
        self._speech_centroid = []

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
            f0 = _estimate_f0(samples)
            if f0 is not None:
                self._speech_f0.append(f0)
            centroid = _spectral_centroid(samples)
            if centroid is not None:
                self._speech_centroid.append(centroid)
        else:
            self._silence_frames += 1
        if self._silence_frames < self.END_SILENCE_FRAMES and self._total_frames < self.MAX_UTTERANCE_FRAMES:
            return None
        if self._speech_frames < self.MIN_SPEECH_FRAMES:
            self._reset_utterance()
            return None
        mean_rms = float(np.mean(self._speech_rms))
        log_rms = float(np.log1p(mean_rms))
        rms_std = float(np.std(self._speech_rms))
        mean_zcr = float(np.mean(self._speech_zcr))
        mean_f0 = float(np.median(self._speech_f0)) if self._speech_f0 else None
        mean_centroid = float(np.median(self._speech_centroid)) if self._speech_centroid else None
        expressiveness = rms_std / max(100.0, mean_rms)
        voiced_ratio = len(self._speech_f0) / max(1, self._speech_frames)
        active_ratio = self._speech_frames / max(1, self._total_frames)
        confidence = round(
            max(0.35, min(0.95, 0.40 + 0.30 * min(1.0, self._speech_frames / 20.0) + 0.25 * voiced_ratio)),
            3,
        )
        calibrated = len(self._rms_baseline) >= 2
        if not calibrated:
            energy_ratio = 1.0
            score = 55
            arousal = 0.0
            tag = 'binh_thuong'
        else:
            base_rms = max(150.0, float(np.median(self._rms_baseline)))
            energy_ratio = mean_rms / base_rms

            def _zscore(value, history, floor_std):
                arr = np.asarray(history, dtype=np.float64)
                med = float(np.median(arr))
                std = max(floor_std, float(np.std(arr)))
                return max(-2.5, min(2.5, (value - med) / std))

            z_rms = _zscore(log_rms, self._log_rms_baseline, 0.22)
            z_cadence = _zscore(active_ratio, self._cadence_baseline, 0.14)
            z_expr = _zscore(expressiveness, self._expr_baseline, 0.12)
            z_zcr = _zscore(mean_zcr, self._zcr_baseline, 0.03)
            z_cent = (
                _zscore(mean_centroid, self._centroid_baseline, 180.0)
                if mean_centroid is not None and len(self._centroid_baseline) >= 2
                else 0.0
            )
            z_f0 = (
                _zscore(mean_f0, self._f0_baseline, 28.0)
                if mean_f0 is not None and len(self._speech_f0) >= 3 and len(self._f0_baseline) >= 2
                else 0.0
            )
            # Weighted speaker-normalized arousal composite (pure numpy, zero scipy).
            composite = (
                0.38 * z_rms
                + 0.20 * z_cent
                + 0.16 * z_cadence
                + 0.14 * z_f0
                + 0.07 * z_expr
                + 0.05 * z_zcr
            )
            raw_score = 50.0 + composite * 24.0
            score = round(max(0.0, min(100.0, raw_score)))
            arousal = round(max(-1.0, min(1.0, composite / 1.45)), 3)
            tag = 'nang_luong_cao' if score >= 65 else 'tram' if score <= 35 else 'binh_thuong'
        # Keep short bursts of loud speech from becoming the new resting voice.
        if not calibrated or abs(arousal) < 0.75:
            self._rms_baseline.append(mean_rms)
            self._log_rms_baseline.append(log_rms)
            self._zcr_baseline.append(mean_zcr)
            self._cadence_baseline.append(active_ratio)
            self._expr_baseline.append(expressiveness)
            if mean_f0 is not None:
                self._f0_baseline.append(mean_f0)
            if mean_centroid is not None:
                self._centroid_baseline.append(mean_centroid)
        self._reset_utterance()
        return {
            'score': score,
            'tag': tag,
            'energy_ratio': round(energy_ratio, 2),
            'active_ratio': round(active_ratio, 2),
            'f0_hz': round(mean_f0, 1) if mean_f0 is not None else None,
            'spectral_centroid_hz': round(mean_centroid, 1) if mean_centroid is not None else None,
            'arousal': arousal,
            'confidence': confidence,
            'calibrated': calibrated,
        }
