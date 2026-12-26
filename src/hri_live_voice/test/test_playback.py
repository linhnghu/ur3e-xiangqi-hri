"""Synthetic PCM regressions. These never open a microphone or a speaker."""

import numpy as np
import pytest

from hri_live_voice.playback import PlaybackGuard


@pytest.fixture
def guard(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr('hri_live_voice.playback.monotonic', lambda: clock[0])
    return PlaybackGuard(), clock


def samples(seed, frames):
    """Independent band-limited signals at playback and microphone rates."""
    rng = np.random.default_rng(seed)
    speaker = np.convolve(rng.normal(0, 6300, 960 * frames), [0.2, 0.6, 0.2], 'same')
    mic = np.interp(np.arange(640 * frames) * 1.5, np.arange(len(speaker)), speaker)
    return speaker.astype('<i2').tobytes(), mic.astype('<i2')


def pcm(signal):
    return signal.astype('<i2').tobytes()


@pytest.mark.parametrize('delay', [0.04, 0.15, 0.38])
def test_delayed_echo_is_silenced_but_frame_duration_does_not_change(guard, delay):
    playback, clock = guard
    speaker, reference = samples(1, 15)
    # A received audio chunk need not end on a 24 kHz to 16 kHz resampling boundary.
    for i in range(0, len(speaker), 1010):
        playback.played(speaker[i : i + 1010])
    clock[0] += delay
    for start in range(0, len(reference), 640):
        clock[0] += 0.04
        frame = pcm(reference[start : start + 640] * 0.23)
        assert playback.filter_mic(frame) == bytes(len(frame))


def test_loud_distorted_echo_tracks_delay_across_frames(guard):
    playback, clock = guard
    speaker, reference = samples(2, 8)
    playback.played(speaker)
    clock[0] += 0.12
    # A loud reflected copy is only suppressed once the delay is consistent.
    reflected = 0.73 * reference + 0.45 * np.roll(reference, 83)
    for offset in range(0, len(reference), 640):
        clock[0] += 0.04
        frame = pcm(reflected[offset : offset + 640])
        result = playback.filter_mic(frame)
        if offset:
            assert result == bytes(len(frame))


def test_near_speech_survives_echo_and_interrupt(guard):
    playback, clock = guard
    speaker, reference = samples(3, 16)
    _, person = samples(4, 16)
    playback.played(speaker)
    clock[0] += 0.14
    assert playback.filter_mic(pcm(reference[:640])) == bytes(1280)
    for offset in range(640, len(reference), 640):
        clock[0] += 0.04
        if offset == 3 * 640:
            playback.stopped()
        frame = pcm(person[offset : offset + 640] + 0.16 * reference[offset : offset + 640])
        assert playback.filter_mic(frame) == frame


def test_stopping_drops_unsent_samples_but_retains_acoustic_tail(guard):
    playback, clock = guard
    speaker, reference = samples(5, 30)
    playback.played(speaker)
    clock[0] += 0.2
    playback.stopped()
    clock[0] += 0.08
    assert playback.filter_mic(pcm(reference[1280:1920])) == bytes(1280)
    queued = pcm(reference[6400:7040])
    assert playback.filter_mic(queued) == queued


def test_no_playback_and_deliberate_later_repeat_are_untouched(guard):
    playback, clock = guard
    speaker, reference = samples(6, 1)
    frame = pcm(reference)
    assert playback.filter_mic(frame) == frame
    playback.played(speaker)
    clock[0] += 0.09
    assert playback.filter_mic(frame) == bytes(1280)
    assert playback.recent_echo()
    clock[0] += 1
    assert playback.filter_mic(frame) == frame
    clock[0] += 1
    assert not playback.recent_echo()


@pytest.mark.parametrize('similar_syllables', [False, True])
def test_echo_is_subtracted_during_double_talk(guard, similar_syllables):
    playback, clock = guard
    speaker, echo = samples(11, 6)
    _, voice = samples(12, 6)
    playback.played(speaker)
    clock[0] += 0.1
    if similar_syllables:
        # Lock onto the real echo, then repeat part of an earlier syllable
        # in a new voice at a different delay.
        for start in (0, 640):
            clock[0] += 0.04
            assert playback.filter_mic(pcm(echo[start : start + 640])) == bytes(1280)
    for start in (0, 640):
        clock[0] += 0.04
        line = voice[start : start + 640]
        if similar_syllables:
            line = line + 0.6 * echo[start : start + 640]
        frame = pcm(line)
        assert playback.filter_mic(frame) == frame
    clock[0] += 0.04
    speech = 0.20 * voice[1280:1920]
    start = 2560 if similar_syllables else 1280
    mixture = speech + 0.32 * echo[start : start + 640]
    recovered = np.frombuffer(playback.filter_mic(pcm(mixture)), dtype='<i2')
    assert np.linalg.norm(recovered - speech) < 0.12 * np.linalg.norm(speech)


@pytest.mark.parametrize("frames", [70, 125])
def test_burst_retains_current_audio(guard, frames):
    playback, clock = guard
    speaker, ref = samples(80, frames)
    playback.played(speaker)
    clock[0] += 0.08
    for offset in range(0, len(ref), 640):
        assert playback.filter_mic(pcm(ref[offset:offset+640] * 0.25)) == bytes(1280)
        clock[0] += 0.04


def test_incomplete_mic_sample(guard):
    playback, clock = guard
    playback.played(samples(20, 10)[0])
    clock[0] += 0.08
    assert playback.filter_mic(b"x") == b"x"
