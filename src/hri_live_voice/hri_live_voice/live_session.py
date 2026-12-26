"""Shared Gemini Live transport, turn-taking and request correlation."""

import json
import os
import signal
import subprocess
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from time import monotonic


@dataclass
class Selection:
    request: int
    moves: list
    position: dict
    future: Future
    timeout: float
    deadline: float = 0
    sent: bool = False


class LiveSession:
    worker_args = ()

    def __init__(self, solo, audio):
        self.solo = solo
        self.audio = self.sound = audio
        self.commentary = True
        self.process = None
        self.ready = False
        self.status = 'Đã tắt'
        self.queue = deque()
        self.selection = None
        self.request_id = 0
        self.turn_id = 0
        self.wake_on_input = False
        self.connected_at = None
        self.reset_turn()

    def reset_turn(self):
        self.origin = None
        self.question = self.input = self.output = ''
        self.automatic = False
        self.exact_line = ''
        self.readback = False
        self.shown = False
        self.discard = False
        self.replacement = None

    def start(self):
        if self.process:
            return
        self.wake_on_input = False
        script = os.getenv('HRI_LIVE_SCRIPT') or os.getenv('HRI_CARO_LIVE_SCRIPT') or str(
            Path(__file__).resolve().parents[1] / 'scripts/run_gemini_live.bash'
        )
        args = ['bash', script, '--controller', *self.worker_args]
        if not self.audio:
            args.append('--silent')
        try:
            self.process = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True, bufsize=0
            )
            for stream in (self.process.stdin, self.process.stdout):
                os.set_blocking(stream.fileno(), False)
        except OSError:
            self.stop('Không khởi động được Gemini Live.')
            return
        self.status = 'Đang kết nối…'
        self.buffer = b''
        self.started = monotonic()

    def stop(self, error=None):
        self.wake_on_input = False
        self.connected_at = None
        if self.selection and not self.selection.future.done():
            self.selection.future.set_exception(ValueError(error or 'Đã dừng Gemini Live'))
        self.selection = None
        self.ready = False
        self.status = 'Mất kết nối' if error else 'Đã tắt'
        proc, self.process = self.process, None
        if proc:
            # The SDK, recorder and player have their own process group.
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=0.4)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()
        self.reset_turn()
        self.queue.clear()
        self.solo.dialogue.reference = None
        self.solo.partner.cancel()
        if error:
            self.solo.dialogue.lines.append(('Hệ thống', error))

    def disconnected(self, error):
        # The idle chat socket can expire during long simulated moves. Never
        # replay old speech, a pending choice or a command already dispatched.
        if not self.ready or self.connected_at is None or monotonic() - self.connected_at < 30:
            self.stop(error)
            return
        idle = not self.origin and not self.selection
        self.stop(None if idle else error)
        if self.audio:
            self.start()
        else:
            self.wake_on_input = True
            self.status = 'Chờ tin nhắn'

    def send(self, kind, value):
        if not self.ready:
            return False
        # Keep a message within PIPE_BUF. Never block camera or robot polling.
        data = {'kind': kind, 'value': value}
        if kind in ('text', 'recall', 'react', 'cut'):
            data['turn'] = self.turn_id
        packet = (json.dumps(data, ensure_ascii=False) + '\n').encode()
        try:
            if len(packet) <= 4096 and self.process.stdin.write(packet) == len(packet):
                return True
        except OSError:
            pass
        self.stop('Không gửi được dữ liệu tới Gemini Live. Hãy kết nối lại.')
        return False

    def poll_selection(self):
        selection = self.selection
        if not selection:
            return
        now = monotonic()
        if not selection.deadline:
            selection.deadline = now + selection.timeout
        if selection.future.done():
            self.selection = None
        elif now >= selection.deadline:
            if selection.sent:
                self.decision({'request': selection.request, 'error': 'timeout'})
            else:
                self.selection = None
                selection.future.set_exception(ValueError('Không kết nối được Gemini Live.'))
        elif self.ready and not selection.sent:
            selection.sent = True
            self.send('choose', {
                'request': selection.request,
                'position': selection.position,
                'timeout': selection.deadline - now,
            })

    def decision(self, result):
        selection = self.selection
        if (
            not selection
            or selection.future.done()
            or not isinstance(result, dict)
            or type(result.get('request')) is not int
            or result['request'] != selection.request
        ):
            return
        self.selection = None
        option = result.get('option')
        if result.get('error') == 'timeout' or monotonic() >= selection.deadline:
            selection.future.set_exception(TimeoutError('Gemini Live chọn nước quá chậm'))
        elif result.get('error') == 'unavailable':
            selection.future.set_exception(ValueError('Không kết nối được Gemini Live để chọn nước'))
        elif (
            set(result) != {'request', 'option'}
            or type(option) is not int
            or not 1 <= option <= len(selection.moves)
        ):
            selection.future.set_exception(ValueError('Gemini Live chưa chọn đúng một nước hợp lệ'))
        else:
            move = selection.moves[option - 1]
            selection.future.set_result(self.selected(move))

    def tick(self):
        if not self.process:
            return
        self.poll_selection()
        if not self.process:
            return
        try:
            proc = self.process
            chunk = proc.stdout.read(65536)
            if chunk:
                *lines, self.buffer = (self.buffer + chunk).split(b'\n')
                for raw in lines:
                    try:
                        msg = json.loads(raw)
                    except ValueError:
                        continue
                    if not isinstance(msg, dict) or not isinstance(msg.get('event'), str):
                        continue
                    event, text = msg['event'], msg.get('text', '')
                    if event in ('input', 'output', 'error', 'speaker_echo') and not isinstance(text, str):
                        continue
                    self.event(event, text)
                    if self.process is not proc:
                        return
            if chunk == b'':
                self.disconnected('Gemini Live đã ngắt. Bấm Kết nối lại để tiếp tục.')
            elif (not self.ready or self.origin) and monotonic() - self.started > 45:
                self.stop('Hết thời gian chờ Gemini Live.')
            elif self.ready and not self.origin and self.queue:
                self.ask(self.queue.popleft())
        except (OSError, ValueError, KeyError):
            self.stop('Không đọc được dữ liệu Gemini Live.')

    def begin(self):
        self.turn_id += 1
        self.origin = self.solo.command_version(), self.solo.dialogue.sequence
        self.started = monotonic()

    def cut(self):
        """Stop obsolete speech immediately, without replaying its input."""
        if not self.origin or self.discard:
            return
        self.keep_interrupted()
        self.discard = True
        self.send('cut', True)

    def resume(self):
        replacement = self.replacement
        self.reset_turn()
        if replacement:
            # Open the next turn only after the worker has closed the muted one.
            if isinstance(replacement, str):
                self.ask(replacement)
            else:
                version, callback = replacement
                if version == (self.solo.command_version(), self.solo.dialogue.sequence):
                    callback()

    def defer_line(self, callback):
        if not self.origin:
            return False
        self.cut()
        if not isinstance(self.replacement, str):
            self.replacement = ((self.solo.command_version(), self.solo.dialogue.sequence), callback)
        return True

    def announce(self, line, *, shown=False):
        if not self.sound:
            if not shown:
                self.solo.dialogue.lines.append(('Mây', line))
            return
        if self.defer_line(lambda: self.announce(line, shown=shown)):
            return
        self.begin()
        self.shown = shown
        self.automatic = True
        self.exact_line = line
        self.send('recall', line)

    def react(self, fact, fallback_line, tone='', actor=''):
        """Let Gemini 4 Live phrase a short, natural reaction to a confirmed board event."""
        if not self.sound:
            self.solo.dialogue.lines.append(('Mây', fallback_line))
            return
        if self.defer_line(lambda: self.react(fact, fallback_line, tone, actor)):
            return
        self.begin()
        self.shown = False
        self.automatic = True
        self.exact_line = ''
        payload = {'fact': fact, 'tone': tone}
        if actor:
            payload['actor'] = actor
        self.send('react', payload)

    def prompt_for(self, text):
        return 'Bạn cùng chơi đang hỏi chuyện: ' + text

    def ask(self, text, automatic=False):
        recall = not automatic and self.asks_last_move(text)
        if recall and (not self.ready or not self.sound):
            if self.origin:
                self.cut()
            self.solo.dialogue.lines.append(('Mây', self.last_move_reply()))
            return
        if self.wake_on_input and not automatic:
            self.start()
        if not automatic and self.process and not self.ready and len(self.queue) < 5:
            self.queue.append(text)
            return
        if self.origin and self.ready and not automatic:
            if recall:
                self.cut()
                self.queue.appendleft(text)
                return
            if (self.output or self.readback) and not self.replacement:
                self.cut()
                self.replacement = text
                return
            if len(self.queue) < 5:
                self.queue.append(text)
            else:
                self.solo.feedback = 'Đang chờ 5 câu. Bạn gửi lại câu cuối sau nhé.'
            return
        if not self.ready or self.origin:
            if not automatic:
                self.solo.feedback = 'Gemini Live chưa kết nối. Vẫn có thể nhập nước đi.'
            return
        self.begin()
        self.question = text
        self.automatic = automatic
        if not automatic:
            self.remember(text)
        if recall:
            self.exact_line = self.last_move_reply()
            self.send('recall', self.exact_line)
        else:
            self.send('text', text if automatic else self.prompt_for(text))

    def event(self, event, text=''):
        solo = self.solo
        if event in ('end', 'interrupted') and type(text) is int and text != self.turn_id:
            return
        if event == 'decision':
            self.decision(text)
        elif event == 'ready':
            self.ready = True
            self.connected_at = monotonic()
            self.status = 'Đang nghe' if self.audio else 'Chỉ nhập chữ'
            self.send('sound', self.sound)
        elif event == 'activity':
            solo.last_conversation = monotonic()
            solo.partner.cancel()
        elif event == 'error':
            self.disconnected(text)
        elif event == 'interrupted':
            if self.origin and not self.discard:
                self.keep_interrupted()
            self.resume()
        elif self.discard:
            if event == 'end':
                self.resume()
            elif event in ('read_board', 'check_input'):
                status = {'status': 'interrupted'}
                if type(text) is int:
                    status['_inspection'] = text
                self.send('board', status)
        elif event in ('read_board', 'check_input'):
            board = self.board()
            if type(text) is int:
                board['_inspection'] = text
            self.send('board', board)
        elif event in ('input', 'output'):
            if not self.origin:
                self.begin()
            if event == 'input':
                self.input += text
                solo.partner.cancel()
            elif event == 'output':
                if self.shown:
                    return
                self.output = self.exact_line or (self.output + text)[:1000]
                if self.readback and not self.opponent_won():
                    # This reaction already covers the player's finishing move.
                    # A later robot confirmation or a win by red gets its own reply.
                    solo.partner.cancel()
                    solo.partner.last_spoken = monotonic()
                elif self.question and not self.automatic and not self.readback:
                    self.remember(self.question, self.output)
        elif event == 'input_end' and self.input.strip() and not self.question and not self.readback:
            # A completed tool turn can precede the spoken answer.
            shown = self.finish()
            self.begin()
            self.readback = True
            self.shown = shown is True
        elif event == 'end' and self.origin:
            self.finish()

    def keep_interrupted(self):
        # Only retain the conversation. A cut-off command is never actionable.
        if self.automatic or self.readback:
            return
        if self.input and self.output and self.classify(self.input)[0] in ('chat', 'hint'):
            self.solo.dialogue.lines.append(('Bạn', self.input.strip()))
            self.remember(self.input, self.output)
        if self.output:
            text = self.output.rstrip()
            if not text.endswith(('.', '?', '!', '…')):
                text = text.rstrip(',') + '…'
            self.solo.dialogue.lines.append(('Mây', text))

    def finish(self):
        solo = self.solo
        answer, speech = self.output.strip(), self.input.strip()
        question = speech or self.question
        automatic = self.automatic
        readback = self.readback
        version, sequence = self.origin
        fresh = version == solo.command_version() and sequence == solo.dialogue.sequence
        # A typed prompt or model output must never re-enter the mic command path.
        user_audio = self.audio and not automatic and not self.question and not readback and speech
        self.reset_turn()
        # A quick reply by the opponent can advance the board during playback.
        # A read-back describes what was heard, never a new command or hint.
        if readback:
            if (
                answer
                and version[0][0] == solo.command_version()[0][0]
                and sequence == solo.dialogue.sequence
            ):
                solo.dialogue.lines.append(('Mây', answer))
            return
        if user_audio:
            # A board update can finish during a speaker command. A newer
            # user request, however, must still supersede that command.
            timely = monotonic() - self.started < 20
            if not fresh or not timely:
                action = self.classify(speech)[0]
                independent = (
                    action in ('sound', 'sound_status', 'surrender', 'clean', 'reset', 'surrender_reset',
                               'pause', 'resume')
                    and timely
                    and sequence == solo.dialogue.sequence
                    and version[0][0] == solo.command_version()[0][0]
                )
                if action != 'chat' and not independent:
                    solo.dialogue.lines.append(('Hệ thống', 'Lượt đã thay đổi. Bạn nói lại nhé.'))
                    return
            if solo.hear(speech, from_live=True) is True:
                # The game already displayed its deterministic response.
                return True
        if not answer or (automatic and not fresh):
            return
        solo.dialogue.lines.append(('Mây', answer))
        solo.last_conversation = monotonic()
        if (
            fresh
            and not automatic
            and question
            and (not user_audio or self.classify(speech)[0] in ('chat', 'hint'))
        ):
            self.remember(question, answer, version=version)
