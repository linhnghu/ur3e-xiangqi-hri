"""Conversation regressions with an isolated Live transport and no robot."""

import json
from concurrent.futures import Future
from dataclasses import replace
from time import monotonic
from unittest.mock import Mock

import pytest

from hri_xiangqi.coach import Puzzle, advice, reason
from hri_xiangqi.game import Game, evaluate
from hri_xiangqi.match import Match
from hri_xiangqi.speech import classify


@pytest.fixture
def m():
    match = Match()
    match.live.ready = True
    match.live.send = Mock(return_value=True)

    def analyze(fn, fen, legal, level):
        result = Future()
        result.set_result(
            [(move, -10 * i) for i, move in enumerate(legal)]
            if fn is evaluate
            else sorted(legal, key=lambda move: move != 'H3E3')
        )
        return result

    match.pool.submit = analyze
    yield match
    match.close()


def last(m):
    return m.dialogue.lines[-1][1]


@pytest.mark.parametrize(
    ('utterance', 'expected'),
    [
        ('Mây ơi, đưa pháo bên phải vào giữa giúp mình nhé!', 'H3E3'),
        ('Pháo trái vào trung tâm', 'B3E3'),
        ('Đưa tốt giữa lên một', 'E4E5'),
        ('Tượng 3 tiến 5', 'G1E3'),
        ('Tướng 5 tiến 1', 'E1E2'),
        ('Mã sang G3', 'H1G3'),
        ('Chuyển pháo từ ô H3 sang E3', 'H3E3'),
    ],
)
def test_natural_moves(utterance, expected):
    assert classify(utterance, Game()) == ('move', expected)


@pytest.mark.parametrize('answer', ['Bên phải nhé', 'Con bên phải', 'Chọn H3', 'Hát ba'])
def test_short_answer(m, answer):
    m.hear('Đưa pháo vào giữa giúp mình')
    assert 'B3' in last(m) and 'H3' in last(m)
    assert not m.busy and not m.game.history
    m.hear(answer)
    assert m.game.history == ['h3e3'] and m.dialogue.options is None


@pytest.mark.parametrize(
    'text',
    [
        'Bên phải à?',
        'Không chọn bên phải',
        'Hay là bên trái',
        'Phải hay trái',
        'Bên phải nhé?',
        'Ừ',
        'Thôi',
        'Khoan đã',
    ],
)
def test_ambiguous_followup_never_moves(m, text):
    m.hear('Đưa pháo tới E3')
    m.hear(text)
    assert not m.busy and not m.game.history


@pytest.mark.parametrize('change', ['stale', 'version', 'cancel', 'chat', 'stop'])
def test_expiring_choice(m, change):
    m.hear('Pháo vào giữa')
    version, at, options = m.dialogue.options
    if change == 'stale':
        m.dialogue.options = version, at - 47, options
    elif change == 'version':
        m.epoch += 1
    elif change == 'cancel':
        m.hear('Hủy')
    elif change == 'stop':
        m.live.stop()
    else:
        m.hear('Kể chuyện đi')
    m.hear('Bên trái')
    assert not m.game.history and not m.busy


def test_followup_is_not_a_command_when_forced_chat(m):
    m.hear('Pháo vào giữa')
    m.hear('Bên phải nhé', chat=True)
    m.live.event('output', 'Từ H3 sang E3 nhé!')
    m.live.event('end')
    assert not m.busy and not m.game.history


def test_hint_and_level_change_do_not_move_for_player(m):
    m.hear('Mây ơi, cho mình một gợi ý')
    m.hear('Nhường mình nhé')
    m.tick()
    assert m.hint == 'H3E3' and not m.game.history and not m.busy
    m.hear('Vì sao?')
    assert 'Pháo' in last(m) and m.reference() == 'H3E3'
    m.hear('Vậy đi như bạn gợi ý đi')
    assert m.game.history == ['h3e3']


def test_cancel_pending_hint(m):
    m.hear('Gợi ý')
    m.hear('Khoan đã')
    m.tick()
    assert not m.busy and not m.hint and m.reference() is None


def test_quiz_never_dispatches(m):
    positions = m.positions.copy()
    m.hear('Đố mình đi')
    assert m.quiz.source == 'B3' and m.quiz.answers == ('B10',)
    m.hear('Gợi ý')
    assert 'B8' in last(m)
    m.hear('B8')
    assert 'ngòi' in last(m) and m.quiz
    m.hear('Pháo hai bình năm')
    assert m.quiz
    m.play('B3B10')
    assert not m.game.turns
    m.hear('Bê mười')
    assert 'Đúng rồi' in last(m) and 'Mã' in last(m)
    assert not m.quiz and m.solved == 1 and m.hint == 'B3B10'
    assert m.reference() == 'B3B10' and not m.game.history
    m.hear('Đố nữa')
    assert m.quiz.source == 'H3'
    m.hear('Xem đáp án')
    assert m.solved == 1 and not m.quiz and m.hint == 'H3H10'
    m.hear('Đố mình')
    m.hear('Thôi đố')
    assert m.solved == 1 and not m.quiz and not m.hint
    assert m.game.history == [] and m.positions == positions and not m.busy


def test_quiz_legal_answers_only_across_positions():
    game = Game()
    for n in range(8):
        for i in range(16):
            quiz = Puzzle.create(game, i)
            for dst in quiz.answers:
                move = quiz.source + dst
                assert move in game.legal and (dst in game.board) == quiz.capture
                assert dst in quiz.answer(game, dst)
                assert 'None' not in reason(game, move)
        for _ in range(2):
            game.commit(game.plan(game.legal[n % len(game.legal)]))


def test_voice_preview_and_interruption(m):
    live = m.live
    live.audio = live.sound = True
    live.event('input', 'Đưa pháo vào giữa.')
    live.event('read_board')
    assert 'bên trái' in live.send.call_args.args[1]['say_exactly']
    assert m.dialogue.options is None
    live.event('input_end')
    live.event('output', 'Bạn chọn Pháo')
    live.event('interrupted')
    live.event('input', 'Bên phải nhé.')
    live.event('read_board')
    assert live.send.call_args.args[1]['say_exactly'] == 'Từ H3 sang E3 nhé!'
    assert not m.game.history
    live.event('input_end')
    live.event('output', 'Từ H3 sang E3 nhé!')
    m.tick()
    live.event('decision', {'request': live.request_id, 'option': 1})
    m.tick()
    live.event('end')
    assert list(m.dialogue.lines).count(('Mây', 'Từ H3 sang E3 nhé!')) == 1
    assert len(m.game.history) == 2 and m.game.history[0] == 'h3e3'
    assert m.partner.note and 'Pháo đầu' in m.partner.note.line


def test_interrupted_or_stale_voice_command_not_replayed(m):
    m.live.audio = True
    m.live.event('input', 'H3E3')
    m.live.event('interrupted')
    m.live.event('end')
    assert not m.game.history
    m.live.event('input', 'H3E3')
    m.epoch += 1
    m.live.event('input_end')
    m.live.event('end')
    assert not m.game.history and not m.busy


def test_voice_guess_is_not_a_move(m):
    m.live.audio = True
    m.hear('Đố mình')
    m.live.event('input', 'B3 sang B10')
    assert 'Đúng rồi' in m.live.board()['say_exactly']
    assert m.quiz and not m.solved
    m.live.event('input_end')
    m.live.event('output', 'B3B10')
    m.live.event('end')
    assert not m.game.history and not m.quiz and m.solved == 1


def test_discussion_has_checked_position_and_name(m):
    m.hear('Mình tên Nam, mới tập chơi.')
    assert 'Nam' in last(m)
    m.hear('Bạn nghĩ sao về H3E3?')
    packet = m.live.board()
    assert packet['player_name'] == 'Nam'
    assert 'Pháo đầu' in packet['discussed']
    assert 'say_exactly' not in packet
    assert len(json.dumps(packet, ensure_ascii=False).encode()) < 3900
    m.live.event('output', 'Bạn có thể đi B3 sang E3.')
    m.live.event('end')
    assert not m.game.history and m.reference() is None


def test_remember_captures_and_undo(m):
    m.hear('B3B10')
    m.tick()
    m.live.event('decision', {'request': m.live.request_id, 'option': m.options.index('A10B10') + 1})
    m.tick()
    m.hear('Vừa rồi mình đi gì?')
    assert 'Pháo B3 ăn ở B10' in last(m)
    m.hear('Mây vừa ăn quân gì?')
    assert 'Pháo ở B10' in last(m)
    m.hear('Tổng kết ván')
    assert 'bạn ăn 1 quân, mình ăn 1 quân' in last(m)
    m.hear('Hoàn tác')
    m.hear('Vừa rồi mình đi gì?')
    assert 'chưa đi' in last(m)


def test_pending_robot_turn_is_not_confirmed(m):
    m.arm = Mock(task=None, error='')
    m.hear('Pháo hai bình năm')
    assert m.pending and m.arm.start.call_count == 1
    m.hear('Robot đang làm gì?')
    assert 'đang đi Pháo H3 sang E3' in last(m)
    m.hear('Mình vừa đi gì?')
    assert 'chưa đi' in last(m)
    assert m.arm.start.call_count == 1


def test_one_nudge_and_opt_out(m):
    m.started = m.last_conversation = monotonic() - 60
    m.tick()
    assert m.partner.note
    m.live.event('activity')
    m.tick()
    assert not m.partner.note
    m.hear('Ít nói thôi')
    assert not m.live.commentary
    m.hear('Bật bình luận')
    assert m.live.commentary


def test_yes_to_hint_only_shows_a_move(m):
    m.started = m.last_conversation = monotonic() - 60
    m.tick()
    m.partner.note = replace(m.partner.note, when=monotonic() - 1)
    m.tick()
    m.hear('Ừ')
    m.tick()
    assert m.hint == 'H3E3' and not m.game.history
    assert 'Pháo đầu' in last(m)
    m.hear('Ừ')
    assert not m.game.history


def test_capture_advice_warns_about_recapture(m):
    assert 'ăn lại' in advice(m.game, 'B3B10')


def test_tone_priority_and_opt_out(m):
    now = monotonic()
    for i in range(13):
        m.mood.add('vui', now - 6 + i * 0.5)
        if i == 5:
            assert 'đùa' not in m.tone()
    assert 'đùa' in m.tone()
    m.hear('Mình đang buồn')
    assert 'nhẹ nhàng' in m.live.board()['tone']
    m.hear('Ít nói thôi')
    assert 'thật gọn' in m.tone()


def test_conversation_replaces_controls(m):
    m.hear('Mây ơi, bạn làm được gì?')
    assert 'Hoàn tác' in last(m)
    m.hear('Đố mình một câu nhé')
    m.hear('Hướng dẫn')
    assert 'Đáp án' in last(m) and m.quiz
    m.hear('Thôi đố')
    m.hear('Mình đầu hàng')
    m.hear('Hướng dẫn')
    assert 'Ván mới' in last(m)
    m.hear('Chơi ván mới nhé')
    assert m.ready and not m.game.result and m.score['black'] == 1


def test_mic_activity_cancels_greeting(m):
    m.live.audio = m.live.sound = True
    m.live.event('ready')
    m.tick()
    assert m.partner.note and m.partner.note.shown
    m.live.event('activity')
    m.tick()
    assert not m.partner.note
    m.hear('Mây ơi, tắt loa giúp mình')
    assert m.live.audio and not m.live.sound
    m.live.send.assert_called_with('sound', False)
    m.hear('Bật loa')
    assert m.live.sound


@pytest.mark.parametrize(
    ('request_text', 'enabled'),
    [
        ('Mây ơi, tắt loa đi.', False),
        ('Mây ơi. Tắt loa đi.', False),
        ('Mây ơi! Bật loa lên.', True),
        ('Tắt tiếng giúp mình nhé', False),
        ('Mây ơi, chỉ nhắn tin thôi', False),
        ('Bạn có thể tắt âm thanh được không?', False),
        ('Mây ơi, bật loa lên.', True),
        ('Bật lại loa giúp mình nhé!', True),
        ('Mở tiếng lại đi', True),
        ('Bật lại giọng nói của Mây', True),
        ('Nói qua loa nhé', True),
    ],
)
def test_spoken_speaker_command_is_applied_once_after_input(m, request_text, enabled):
    live = m.live
    live.audio = True
    live.sound = not enabled
    live.event('input', request_text)
    preview = live.board()
    assert 'say_exactly' in preview and preview['speaker_on'] is not enabled
    live.send.assert_not_called()
    live.event('input_end')
    live.event('output', preview['say_exactly'])
    live.event('end')
    live.send.assert_called_once_with('sound', enabled)
    assert live.sound is enabled and live.audio and live.ready
    assert not m.game.history and not m.busy
    assert list(m.dialogue.lines).count(('Mây', preview['say_exactly'])) == 1


@pytest.mark.parametrize(
    'line',
    [
        'Đừng tắt loa',
        'Nếu mình tắt loa thì sao?',
        'Có nên bật loa không?',
        'Tắt loa hoặc bật loa',
        'Tắt mic',
        'Tắt loa và chuyển H3 sang E3',
    ],
)
def test_discussion_never_toggles_speaker(line):
    assert classify(line, Game(), spoken=True)[0] == 'chat'


def test_speaker_does_not_cancel_choice_or_turn_off_microphone(m):
    m.live.audio = m.live.sound = True
    m.hear('Đưa pháo vào giữa')
    m.hear('Tắt âm thanh đi')
    m.hear('Mây ơi, loa đang bật không?')
    assert 'đang tắt' in last(m) and not m.live.sound and m.live.audio
    m.hear('Mở loa lại')
    assert m.live.sound and not m.game.history
    m.hear('Bên phải nhé')
    assert m.game.history == ['h3e3']


def test_board_update_during_speaker_command(m):
    m.live.audio = m.live.sound = True
    m.live.event('input', 'Tắt loa đi')
    m.epoch += 1
    m.live.event('end')
    assert not m.live.sound and m.live.audio and not m.game.history


def test_speaker_request_does_not_enable_sensors(m):
    m.hear('Bật loa lên')
    assert 'chỉ dùng chữ' in last(m)
    assert not m.live.audio and not m.live.sound
    m.live.send.assert_not_called()


@pytest.mark.parametrize(
    ('played', 'heard'),
    [
        ('Pháo hai bình năm.', 'Pháo 2 bình 5'),
        ('Thử Pháo hai bình năm nhé!', 'V2 bình 5'),
        ('Thử Pháo hai bình năm nhé!', 'Đi Pháo hai bình năm'),
        ('Từ H3 sangE3 nhé!', 'H3 sang E3'),
        ('Bạn thử Xe một tiến một.', 'Xe 1 tấn 1'),
        ('Mây ơi, tắt loa đi.', 'Mây ơi. Tắt loa đi.'),
        ('Bạn muốn gợi ý không?', 'Bạn muốn gợi ý không?'),
        ('Thử Pháo H3 sang E3 nhé.', 'Hát ba sang E ba.'),
        ('Bạn có thể đi Pháo 2 bình 5.', 'Pháo hai bình năm'),
        ('Pháo hai bình năm.', 'Pháo'),
        ('H3 sang E3', 'H3E3'),
    ],
)
@pytest.mark.parametrize('ending', ['end', 'read_board', 'check_input', 'input_end'])
def test_echo_cannot_dispatch_or_start_a_chat_loop(m, played, heard, ending):
    live = m.live
    live.audio = live.sound = True
    live.event('speaker_echo', played)
    live.event('interrupted')
    live.event('input', heard)
    live.event(ending)
    if ending in ('read_board', 'check_input'):
        assert live.send.call_args.args == ('board', {'status': 'interrupted'})
    live.event('end')
    assert not live.origin and not live.discard
    assert not m.game.history and not m.busy and m.dialogue.sequence == 0


def test_distinct_speech_can_interrupt_an_echoing_question(m):
    live = m.live
    live.audio = live.sound = True
    m.hear('Đưa pháo vào giữa')
    live.event('speaker_echo', last(m))
    live.event('interrupted')
    live.event('input', 'Bên phải nhé')
    live.event('end')
    assert m.game.history == ['h3e3']


@pytest.mark.parametrize('source', ['typed', 'addressed', 'later', 'no_echo'])
def test_player_can_choose_the_spoken_suggestion(m, source):
    live = m.live
    live.audio = live.sound = True
    if source != 'no_echo':
        live.event('speaker_echo', 'Thử Pháo H3 sang E3 nhé.')
    if source == 'typed':
        m.hear('H3 sang E3')
    else:
        if source == 'later':
            live.last_echo = (monotonic() - 3, live.last_echo[1])
        live.event('input', ('Mây ơi, ' if source == 'addressed' else '') + 'H3 sang E3')
        live.event('end')
    assert m.game.history == ['h3e3']


def test_short_confirmation_is_not_a_move_without_a_suggestion(m):
    m.hear('Vậy đi như Mây gợi ý đi')
    assert not m.busy and not m.game.history
    assert 'từ ô nào' in last(m)


def test_undo_is_announced_once(m):
    m.hear('B3B10')
    m.tick()
    m.live.event('decision', {'request': m.live.request_id, 'option': 1})
    m.tick()
    count = len(m.dialogue.lines)
    m.hear('Cho mình đi lại')
    assert not m.game.history and len(m.dialogue.lines) == count + 2
