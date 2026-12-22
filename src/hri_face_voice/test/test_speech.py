from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from hri_face_voice.speech import (
    AUDIO_BYTES, UtteranceBuffer, VietnameseSpeech, is_clipping, prepare_audio,
)


SILENCE = bytes(AUDIO_BYTES)
QUIET = np.tile(np.array([-80, 80], dtype='<i2'), AUDIO_BYTES // 4).tobytes()
LOUD = np.tile(np.array([-900, 900], dtype='<i2'), AUDIO_BYTES // 4).tobytes()


def feed(buffer, packets):
    return [result for packet in packets if (result := buffer.add(packet)) is not None]


def test_quiet_voice_keeps_onset_and_brief_pause_and_resets():
    vad = Mock(return_value=np.ones(5))
    buffer = UtteranceBuffer(vad=vad)
    packets = [SILENCE] * 20 + [QUIET] * 8 + [SILENCE] * 12 + [QUIET] * 8
    assert feed(buffer, packets + [SILENCE] * 19) == []
    assert buffer.add(SILENCE) == b''.join(packets[8:]) + SILENCE * 8
    assert feed(buffer, [LOUD] * 8 + [SILENCE] * 20) == [LOUD * 8 + SILENCE * 8]
    assert all(call.args[0].size % 512 == 0 for call in vad.call_args_list)


def test_background_noise_does_not_hold_sentence_open():
    vad = Mock(side_effect=[np.ones(5)] * 2 + [np.r_[np.ones(5), np.zeros(5)]] * 5)
    buffer = UtteranceBuffer(vad=vad)
    assert feed(buffer, [QUIET] * 8 + [LOUD] * 20) == [QUIET * 8 + LOUD * 8]


def test_short_click_and_dc_offset_are_ignored():
    vad = Mock(return_value=np.array([0.9, 0.8, 0.1, 0.1, 0.1]))
    dc = np.full(AUDIO_BYTES // 2, 1500, dtype='<i2').tobytes()
    assert feed(UtteranceBuffer(vad=vad), [LOUD] * 4 + [dc] * 24) == []
    vad.assert_called_once()


def test_explicit_energy_floor_and_bad_packets():
    vad = Mock()
    buffer = UtteranceBuffer(250, vad=vad)
    assert feed(buffer, [QUIET] * 40) == []
    vad.assert_not_called()
    with pytest.raises(ValueError):
        buffer.add(b'bad')


def test_continuous_speech_is_bounded():
    buffer = UtteranceBuffer(vad=lambda audio: np.ones(5))
    assert feed(buffer, [LOUD] * 300) == [LOUD * 300]


def test_gain_is_bounded_and_both_clipping_directions_are_detected():
    assert not is_clipping(QUIET)
    assert np.max(prepare_audio(QUIET)) == pytest.approx(80 * 16 / 32768)
    assert not prepare_audio(SILENCE).any()
    for rail in (-32768, 32767):
        packet = np.array([rail] * 10 + [20] * 630, dtype='<i2').tobytes()
        assert is_clipping(packet)
        assert np.max(np.abs(prepare_audio(packet))) <= 0.901


def test_whisper_skips_unreliable_segments_and_receives_hints():
    recognizer = VietnameseSpeech.__new__(VietnameseSpeech)
    recognizer.hotwords = 'cờ ca rô'
    recognizer.model = Mock()
    recognizer.model.transcribe.return_value = ([
        SimpleNamespace(text='  Xin chào ', no_speech_prob=0.1, avg_logprob=-0.3),
        SimpleNamespace(text='nhiễu', no_speech_prob=0.8, avg_logprob=-0.2),
        SimpleNamespace(text='không rõ', no_speech_prob=0.2, avg_logprob=-1.5),
    ], None)
    assert recognizer.transcribe(QUIET) == 'Xin chào'
    options = recognizer.model.transcribe.call_args.kwargs
    assert options['language'] == 'vi'
    assert options['hotwords'] == 'cờ ca rô'
    assert not options['vad_filter']


def test_real_silero_rejects_steady_noise():
    pytest.importorskip('faster_whisper')
    noise = np.random.default_rng(23).normal(0, 1000, 16 * 16000).astype('<i2').tobytes()
    packets = [noise[i:i + AUDIO_BYTES] for i in range(0, len(noise), AUDIO_BYTES)]
    assert feed(UtteranceBuffer(), packets + [SILENCE] * 24) == []


def test_dialogue_short_pause_and_echo_reset():
    buf = UtteranceBuffer(vad=Mock(return_value=np.ones(5)), silence_batches=4)
    assert feed(buf, [LOUD] * 8 + [SILENCE] * 16) == [LOUD * 8 + SILENCE * 8]
    assert not feed(buf, [LOUD] * 9)
    buf.reset()
    assert not feed(buf, [SILENCE] * 20)
