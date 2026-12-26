"""One local game. Commit a turn only after all of its transfers succeed."""

import json
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from time import monotonic

from hri_live_voice.player import LEVELS
from hri_ur3e_sim.layout import Transfer, after

from . import MAX_MESSAGE_CHARS
from .adaptation import (
    MAX_ELO,
    MIN_ELO,
    TAG_TTL,
    MoodWindow,
    adapt,
    grade,
    load_profile,
    save_profile,
    speech_sentiment_details,
)
from .coach import (
    advice,
    explain_illegal,
    board_context,
    move_event_fact,
    opening_name,
    player_appraisal,
    reaction,
)
from .dialogue import interpret, offline_small_talk, recent
from .game import Game, evaluate, rank_moves, reset_route, squares
from .speech import XiangqiLive, mood_report


@dataclass(frozen=True)
class Note:
    when: float
    line: str
    shown: bool = False
    invitation: str = ''
    fact: str = ''
    actor: str = ''
    exact: bool = False
    version: tuple = None


@dataclass
class Conversation:
    lines: deque = field(default_factory=lambda: deque(maxlen=100))
    sequence: int = 0
    rejected: tuple = None
    reference: tuple = None
    options: tuple = None
    name: str = ''
    invitation: tuple = None
    note: Note = None
    last_spoken: float = 0.0

    def cancel(self):
        self.note = None


class Match:
    def __init__(
        self,
        arm=None,
        *,
        offline=False,
        audio=False,
        publish=lambda state: None,
        level='auto',
        debug=False,
        profile_path=None,
    ):
        self.arm = arm
        self.publish = publish
        self.offline = offline
        self.profile_path = profile_path
        saved = load_profile(profile_path)
        self.seed_rating = (
            {'player_elo': saved['player_elo'], 'rated_moves': saved['rated_moves']}
            if saved['rated_moves'] > 0
            else None
        )
        self.pool = ThreadPoolExecutor(1)
        self.game = Game()
        self._selection = None
        self.positions = self.game.positions.copy()
        self.dialogue = self.partner = Conversation(name=saved['name'])
        self.role = 'friend'
        self.last_opening = saved.get('last_opening', '')
        self.profile_games = saved.get('games_played', 0)
        self.profile_wins = saved.get('wins', 0)
        self.profile_losses = saved.get('losses', 0)
        self.profile_draws = saved.get('draws', 0)
        self.last_appraisal_turn = -10
        self.think_times = deque(maxlen=6)
        self.last_eval_cp = None
        self.last_eval_swing = 0.0
        self.override = level
        self.debug = debug
        self.report = None
        self.score = {'red': 0, 'black': 0, 'draw': 0}
        self.mood = MoodWindow()
        self.rounds = []
        self.review = None
        self.assisted = set()
        self.started = None
        self.last_conversation = monotonic()
        self.context = self.estimate()
        self.feedback = ''
        self.live = XiangqiLive(self, audio)
        self.plan = deque()
        self.pending = self.analysis = self.choice = None
        self.interrupted_plan = None
        self.failed = False
        self.provider = ''
        self.hint = None
        self.quiz = None
        self.solved = saved['solved']
        self.quiz_index = 0
        self.offered = False
        self.greeted = False
        self.epoch = 0
        self.paused = False
        self.pause_started = None
        self.paused_total = 0.0
        self.was_paused_this_turn = False
        self.absent_since = None
        self.nudge_declines = 0
        self.last_text_emotion = None
        self.last_prosody = None
        self.debug_events = deque(maxlen=12)
        self.session_start = monotonic()
        if self.dialogue.name and self.last_opening:
            greeting = (
                f'Chào {self.dialogue.name}, gặp lại bạn rồi! '
                f'Lần trước bạn mở {self.last_opening}, hôm nay thử lại hay đổi bài mới đây?'
            )
        elif self.dialogue.name:
            greeting = (
                f'Chào {self.dialogue.name}, gặp lại bạn rồi! '
                'Bạn cầm Đỏ đi trước nhé. Thử “Pháo 2 bình 5” hoặc nói “Đố mình” để khởi động.'
            )
        else:
            greeting = (
                'Chào bạn, mình là Mây! Bạn cầm Đỏ, đi trước nhé. '
                'Thử “Pháo 2 bình 5” hoặc nói “Đố mình” để khởi động.'
            )
        self.notice(greeting, 'Mây')
        self.report_state()

    def notice(self, line, role='Bàn cờ'):
        self.dialogue.lines.append((role, line))

    def command_version(self):
        return self.game.version, self.epoch

    def report_state(self):
        adaptation = self.context
        if not self.debug:
            # Keep the existing ROS schema in a regular game.
            adaptation = {
                k: self.context[k]
                for k in (
                    'level',
                    'auto_level',
                    'level_source',
                    'expression_hint',
                    'thinking_seconds',
                    'samples',
                    'smiles',
                    'sad_labels',
                )
            }
        self.publish(
            dict(
                **self.game.snapshot(),
                provider=self.provider,
                adaptation=adaptation,
                simulation=bool(self.arm),
                positions=self.positions.copy(),
                pending=self.pending[0] if self.pending else None,
                feedback=self.feedback,
            )
        )

    @property
    def busy(self):
        return bool(self.pending or self.review or self.analysis or self.choice)

    @property
    def can_recover(self):
        return bool(
            self.arm and (self.arm.error or self.interrupted_plan)
            and getattr(self.arm, 'task', None) is None and not self.busy
        )

    @property
    def synced(self):
        return self.positions == self.game.positions and self.interrupted_plan is None and (
            not self.arm or (not self.arm.error and self.arm.ready(self.positions))
        )

    @property
    def ready(self):
        return not self.busy and not self.game.result and self.synced

    @property
    def status(self):
        if self.arm and (self.arm.error or self.interrupted_plan):
            return 'Tay máy đã dừng · Thử lại'
        if self.pending:
            return {'turn': 'UR3e đang đi', 'undo': 'Đang hoàn tác', 'reset': 'Đang xếp lại bàn'}[
                self.pending[0]
            ]
        if not self.synced:
            return 'Chờ UR3e'
        if self.game.result:
            return {'red': 'Bạn thắng', 'black': 'Mây thắng', 'draw': 'Hòa cờ'}[self.game.result]
        if self.paused:
            return 'Đang tạm dừng   ·   Chờ bạn'
        if self.quiz:
            return f'Câu đố {self.quiz_index}   ·   Chọn ô đích'
        if self.busy:
            return 'Mây đang nghĩ'
        return 'Lượt bạn' if self.game.red else 'Lượt Mây'

    def _observe_at(self, t, thinking):
        baseline_think = (
            sum(self.think_times) / len(self.think_times) if len(self.think_times) >= 2 else None
        )
        last_grade = self.rounds[-1]['grade'] if self.rounds else None
        mat_diff = board_context(self.game)['diff'] if self.game.turns else 0.0
        return self.mood.observe(
            t,
            thinking,
            self.report,
            baseline_think=baseline_think,
            last_grade=last_grade,
            material_diff=mat_diff,
            in_check=self.game.check,
            eval_swing=getattr(self, 'last_eval_swing', 0.0),
        )

    def _effective_thinking(self, now):
        if self.started is None:
            return 0.0
        active_pause = max(0.0, now - self.pause_started) if (self.paused and self.pause_started is not None) else 0.0
        return max(0.0, now - self.started - self.paused_total - active_pause)

    def _resume_from_pause(self):
        if not self.paused:
            return
        now = monotonic()
        if self.pause_started is not None:
            self.paused_total += max(0.0, now - self.pause_started)
        self.paused = False
        self.pause_started = None
        self.last_conversation = now
        self.absent_since = None

    def log_debug(self, tag, detail):
        """Record a compact timestamped diagnostic event for DebugView."""
        self.debug_events.append((round(monotonic() - self.session_start, 1), str(tag), str(detail)[:96]))

    def debug_snapshot(self):
        """Return a JSON-serializable snapshot of live HRI diagnostics."""
        obs = self.observe()
        ctx = board_context(self.game)
        now = monotonic()
        idle_elapsed = round(max(0.0, now - max(self.started, self.last_conversation)), 1) if self.started is not None else 0.0
        return {
            'status': self.status,
            'role': self.role,
            'mode': self.override,
            'phase': ctx['phase'],
            'material_diff': ctx['diff'],
            'in_check': self.game.check,
            'paused': self.paused,
            'offered': self.offered,
            'nudge_delay_s': self.nudge_delay(),
            'nudge_declines': self.nudge_declines,
            'idle_elapsed_s': idle_elapsed,
            'avg_think_s': round(sum(self.think_times) / len(self.think_times), 1) if self.think_times else None,
            'eval_cp': self.last_eval_cp,
            'eval_swing': round(float(self.last_eval_swing), 1),
            'provider': self.provider,
            'live_status': self.live.status,
            'tone': self.tone(),
            'observation': obs,
            'last_text_emotion': self.last_text_emotion,
            'last_prosody': self.last_prosody,
            'rounds': list(self.rounds[-8:]),
            'events': list(self.debug_events),
        }

    def touch_activity(self):
        """Record active UI interaction (board click / typing) and cancel pending idle nudges."""
        self.last_conversation = monotonic()
        if self.partner.note and self.partner.note.invitation:
            self.partner.cancel()
            self.offered = False

    def observe(self):
        t = monotonic()
        return self._observe_at(t, min(90.0, self._effective_thinking(t)))

    def estimate(self):
        last = self.rounds[-1] if self.rounds else self.seed_rating
        return adapt(self.observe(), last, self.override, self.rounds[-1] if self.rounds else None)

    def persist_profile(self):
        if not self.profile_path:
            return
        last = self.rounds[-1] if self.rounds else self.seed_rating
        save_profile(
            self.profile_path,
            player_elo=last['player_elo'] if last else 1200,
            rated_moves=last['rated_moves'] if last else 0,
            name=self.dialogue.name,
            solved=self.solved,
            last_opening=self.last_opening,
            games_played=self.profile_games,
            wins=self.profile_wins,
            losses=self.profile_losses,
            draws=self.profile_draws,
        )

    def nudge_delay(self):
        """Adapt idle hint invitation delay to the player's recent thinking cadence."""
        if len(self.think_times) < 2:
            base = 55.0
        else:
            avg_think = sum(self.think_times) / len(self.think_times)
            base = float(max(30.0, min(75.0, round(avg_think * 2.2))))
        affect = self.observe().get('affect_state', 'balanced')
        if affect == 'tired':
            delay = float(min(95.0, round(base * 1.35)))
        elif affect in ('confused', 'focused'):
            delay = float(min(90.0, round(base * 1.25)))
        elif affect == 'anxious':
            delay = float(max(28.0, round(base * 0.85)))
        else:
            delay = base
        if self.nudge_declines:
            delay = float(min(110.0, delay + 20.0 * min(2, self.nudge_declines)))
        return delay

    def _build_idle_nudge(self, obs):
        """Generate a context-aware idle check-in that never calls Move 0 'căng'."""
        affect = obs.get('affect_state', 'balanced')
        if affect == 'bored':
            return 'Thế này hơi êm nhỉ, hay thử một câu đố cờ cho đổi gió không?', 'quiz'
        if not self.game.turns:
            line = (
                'Cứ thong thả nhé, khi nào rảnh tay bạn cứ đi nước đầu tiên — '
                'hoặc muốn mình gợi ý một nước khai cuộc thì bảo nhé?'
            )
            return line, 'hint'
        if self.game.check:
            return 'Tướng đang bị chiếu, nếu bạn cần mình gợi ý một đường đỡ thì cứ bảo nhé?', 'hint'
        if affect == 'tired':
            line = (
                'Mình thấy bạn có vẻ cần nghỉ tay chút, cứ thong thả nha — '
                'hoặc muốn mình gợi ý một nước nhẹ nhàng thì bảo mình?'
            )
            return line, 'hint'
        if affect in ('focused', 'confused'):
            line = (
                'Bạn đang tính kỹ quá, cứ từ từ nhé; '
                'lúc nào muốn mình gợi ý thử một hướng thì bảo mình.'
            )
            return line, 'hint'
        if affect == 'anxious':
            line = (
                'Không cần vội đâu nhé, thế này vẫn còn đường xoay xở — '
                'muốn mình gợi ý thử một nước không?'
            )
            return line, 'hint'
        if affect == 'frustrated':
            return 'Cứ thong thả nha, thế này mình gợi ý một nước mở đường cho bạn nhé?', 'hint'
        nudges = (
            'Cứ thong thả suy nghĩ nha, nếu cần mình gợi ý một nước thì cứ bảo.',
            'Bạn đang cân nhắc nước tiếp theo à? Cần mình gợi ý một nước thì cứ nói nhé.',
            'Mình gợi ý một nước nhé?',
        )
        return nudges[len(self.game.turns) % len(nudges)], 'hint'

    def tone(self):
        """Suggest delivery without asking Gemini to label a person's feelings."""
        if not self.live.commentary:
            return 'Trả lời thật gọn, đi thẳng vào ý, không trêu hay mời chơi thêm.'
        role_hint = {
            'coach': 'Đóng vai người hướng dẫn ân cần, gợi mở.',
            'rival': 'Đóng vai đối thủ dí dỏm, hào hứng nhưng tôn trọng.',
        }.get(self.role, '')
        obs = self.observe()
        trend = obs['expression_hint']
        affect = obs.get('affect_state', 'balanced')
        if affect == 'tired':
            base = 'Giọng nhẹ nhàng, êm dịu, nói ngắn gọn để người chơi đỡ mệt, không giục.'
        elif affect == 'confused':
            base = 'Giọng điềm tĩnh, khuyến khích nhẹ, để người chơi có không gian tự tìm nước mà không vội tiết lộ lời giải.'
        elif affect == 'focused':
            base = 'Giọng thật gọn và yên tĩnh để người chơi tập trung tính nước.'
        elif affect == 'anxious':
            base = 'Giọng nhẹ nhàng, trấn an, nhắc người chơi cứ thong thả không cần vội.'
        elif affect == 'surprised':
            base = 'Giọng sôi nổi, thích thú hưởng ứng pha bất ngờ trên bàn cờ.'
        elif affect == 'excited':
            base = 'Giọng vui vẻ hào hứng, có thể đùa nhẹ ăn mừng nhịp cờ kịch tính.'
        elif affect == 'bored':
            base = 'Giọng hoạt bát, pha chút đùa hóm hỉnh và khơi gợi thế cờ kịch tính để tăng hứng thú.'
        elif affect == 'frustrated' or trend == 'buon':
            base = 'Giọng nhẹ nhàng, ấm áp, kiên nhẫn và động viên, tránh chọc ghẹo.'
        elif trend == 'vui' or affect == 'flow':
            base = 'Giọng vui vẻ, thân thiện; có thể đùa nhẹ duyên dáng nếu hợp chuyện.'
        else:
            base = 'Giọng tự nhiên, gần gũi, nhịp nói theo cách trò chuyện của người chơi.'
        return f'{base} {role_hint}'.strip()

    def set_level(self, level, *, notify=True):
        if level not in LEVELS and not (type(level) is int and MIN_ELO <= level <= MAX_ELO):
            raise ValueError('Mức chơi không hợp lệ.')
        self.override = level
        if notify:
            self.notice('Đã đổi nhịp chơi.')
        self.reconsider()

    def set_sound(self, enabled):
        self.live.sound = self.live.audio and enabled
        self.live.send('sound', self.live.sound)

    def reconsider(self):
        # Only reselect an unsubmitted reply. Never restart a robot transfer.
        if self.pending or self.review:
            if self.review or (self.pending[0] == 'turn' and self.pending[1].red):
                self.observation = self._observe_at(monotonic(), self.observation['thinking_seconds'])
            return
        if self.game.red:
            self.context = self.estimate()
            self.report_state()
        elif not self.game.result and self.rounds:
            self.observation = self._observe_at(monotonic(), self.observation['thinking_seconds'])
            self.update_reply(self.rounds[-1]['grade'], replace=True)
            if not (self.analysis or self.choice):
                return
            if self.analysis:
                self.analysis.cancel()
            if self.choice:
                self.choice.cancel()
            self.analysis = self.choice = None
            self.think()

    def reference(self):
        return recent(self.dialogue.reference, self.command_version(), ttl=120)

    @property
    def selected(self):
        if self._selection:
            version, cell = self._selection
            if version == self.command_version() and self.game.board.get(cell, '').isupper():
                return cell
        return None

    def select(self, cell):
        if cell != self.selected:
            self.dialogue.sequence += 1
            self.dialogue.reference = self.dialogue.options = None
        self._selection = (self.command_version(), cell) if cell else None
        self.feedback = ''

    def choice_cells(self):
        pairs = [squares(move) for move in self.offered_moves()]
        index = 1 if len({src for src, _ in pairs}) == 1 else 0
        return tuple(dict.fromkeys(pair[index] for pair in pairs))

    def offered_moves(self):
        return recent(self.dialogue.options, self.command_version()) or ()

    def interpret(self, text, *, spoken=False):
        return interpret(self, text, spoken=spoken)

    def say(self, line, *, from_live=False):
        self.notice(line, 'Mây')
        if not from_live and self.live.ready and self.live.sound:
            # Let the current voice turn finish. A new user turn cancels the note.
            self.partner.note = Note(monotonic(), line, shown=True)

    def hear(self, text, *, from_live=False, chat=False):
        """Handle one player turn. True means the UI has handled the reply."""
        text = text.strip()
        if not text:
            return
        if len(text) > MAX_MESSAGE_CHARS or re.search(r'sk-|aq\.ab|aiza[\w-]{8,}', text, re.I):
            self.feedback = 'Tin nhắn quá dài hoặc chứa khóa truy cập.'
            return
        action, value, line = ('chat', text, '') if chat else self.interpret(text, spoken=from_live)
        self.touch_activity()
        self.partner.cancel()
        self.dialogue.sequence += 1
        self.feedback = ''
        if action == 'reply' and value and value not in self.game.legal:
            self.dialogue.rejected = self.command_version(), monotonic(), line
        self.notice(text, 'Bạn')
        self.log_debug('HEAR', f'{action}: {text[:52]}')
        # A speaker adjustment should leave the board conversation intact,
        # including a pending choice of piece and the last suggested move.
        if action in ('sound', 'sound_status'):
            if action == 'sound':
                self.set_sound(value)
            self.say(line, from_live=from_live)
            return True
        if action != 'repeat':
            self.dialogue.options = None
        self.dialogue.invitation = None
        if action in (
            'move',
            'cancel',
            'undo',
            'reset',
            'clean',
            'surrender',
            'surrender_reset',
            'quiz',
            'leave_quiz',
            'solved',
            'reveal',
            'which',
            'hint',
        ):
            self.dialogue.reference = None
        if action == 'chat':
            mood = mood_report(text)
            if mood:
                self.report = mood, monotonic() + TAG_TTL
                if self.override == 'auto':
                    self.reconsider()
            else:
                t0 = monotonic()
                sent = speech_sentiment_details(text)
                ms = (monotonic() - t0) * 1000.0
                if sent is not None:
                    self.last_text_emotion = {**sent, 'text': text[:48], 'latency_ms': round(ms, 1)}
                    self.log_debug(
                        'TEXT',
                        f'{sent.get("source", "?")} {sent["tag"]} ({sent["score"]}) {ms:.1f}ms',
                    )
                    self.mood.add_speech(
                        sent['score'],
                        monotonic(),
                        sent['tag'],
                        arousal=sent.get('arousal'),
                        confidence=sent.get('confidence', 0.82),
                    )
                    if self.override == 'auto':
                        self.reconsider()
            if self.offline:
                if mood:
                    self.say(
                        {
                            'buon': 'Mình nghe rồi. Cứ chơi thong thả thôi nhé.',
                            'vui': 'Nghe bạn vui là mình cũng hứng theo, chơi tiếp nào!',
                            'binh_thuong': 'Ừ, mình cứ thong thả chơi tiếp nhé.',
                            'met': 'Mệt rồi thì mình đánh nhẹ nhàng chậm rãi nhé, lúc nào muốn nghỉ cứ bảo.',
                            'cang_thang': 'Hít thở chút thôi, ván cờ vui là chính, cứ thong thả nhé.',
                            'chan': 'Nghe bạn nói thế, hay để mình đẩy nhịp cờ lên hoặc đố một câu nhé!',
                            'boi_roi': 'Mình cùng xem từng nước nhé. Bạn muốn mình gợi ý không?',
                            'lo_lang': 'Bạn cứ từ từ nhé, mình cùng xem cách đỡ.',
                            'ngac_nhien': 'Bất ngờ nhỉ! Bạn muốn xem lại nước vừa rồi không?',
                            'phan_khich': 'Ván này thú vị thật, mình chơi tiếp nhé!',
                        }[mood]
                    )
                    return True
                reply = offline_small_talk(text, self.dialogue.name)
                if reply:
                    self.notice(reply, 'Mây')
                    return True
                self.notice('Chế độ cục bộ hỗ trợ nước đi, “Gợi ý”, “Đố mình” và “Tổng kết ván”.', 'Mây')
            elif not from_live:
                self.live.ask(text)
            return
        if not from_live:
            self.live.queue.clear()
            self.live.replacement = None
            self.live.cut()
        if action == 'name':
            self.dialogue.name = value
            self.persist_profile()
        elif action == 'pause':
            if self.quiz:
                self.quiz = self.hint = None
                self.epoch += 1
            if not self.paused:
                self.paused = True
                self.pause_started = monotonic()
                self.was_paused_this_turn = True
                self.log_debug('PAUSE', 'Người chơi tạm dừng')
            self.partner.cancel()
            self.report_state()
        elif action == 'resume':
            self._resume_from_pause()
            self.log_debug('PAUSE', 'Tiếp tục ván cờ')
            self.report_state()
        elif action == 'decline_nudge':
            self.nudge_declines = min(2, self.nudge_declines + 1)
        elif action == 'quiet':
            self.live.commentary = not value
        elif action == 'role':
            self.role = value
        elif action == 'which':
            if self.selected and any(squares(move)[0] != self.selected for move in value):
                self._selection = None
            self.hint = None
            self.dialogue.options = self.command_version(), monotonic(), value
        elif action in ('quiz', 'leave_quiz', 'solved', 'reveal'):
            self._resume_from_pause()
            self.epoch += 1
            self.quiz = value if action == 'quiz' else None
            self.started = None
            self.paused_total = 0.0
            self.quiz_index += int(action == 'quiz')
            self.solved += int(action == 'solved')
            self.hint = value if action in ('solved', 'reveal') else None
            if self.hint:
                self.assisted.add(self.hint)
                self.dialogue.reference = self.command_version(), monotonic(), self.hint
            if action == 'solved':
                self.mood.add_behavior('quiz_solved', monotonic())
                self.persist_profile()
        elif action in LEVELS:
            self.set_level(action, notify=False)
        elif action == 'cancel':
            self._selection = None
            self.hint = None
            if self.analysis and self.for_hint:
                self.analysis.cancel()
                self.analysis = None
        elif action == 'move':
            self._resume_from_pause()
            if from_live:
                self.say(line, from_live=True)
            self.play(value, from_live=from_live)
            return True
        elif action == 'hint':
            self._resume_from_pause()
            self.mood.add_behavior('hint', monotonic())
            self.think(hint=True)
            return True
        elif action == 'retry':
            if self.can_recover:
                self._recover_arm()
                return True
            if not self.offline and not self.live.process:
                self.live.start()
            if not self.game.red and not self.game.result:
                self.think()
        elif action in ('surrender', 'surrender_reset', 'reset', 'clean', 'undo') and self._hear_table_command(
            action, line, from_live
        ):
            return True
        if action in ('undo', 'reset', 'clean') and not self.pending:
            return True  # The 2D board has already confirmed the result.
        if line:
            self.say(line, from_live=from_live)
            return True

    def _cancel_thinking(self):
        for attr in ('review', 'analysis', 'choice'):
            future = getattr(self, attr, None)
            if future is not None:
                future.cancel()
                setattr(self, attr, None)

    def _hear_table_command(self, action, line, from_live):
        self._resume_from_pause()
        if action == 'surrender':
            self._cancel_thinking()
            self.game.end('black', 'Bạn đầu hàng')
            self.finished(announce=not from_live)
            if from_live and line:
                self.notice(line, 'Mây')
            return True
        if action == 'surrender_reset':
            self._cancel_thinking()
            if not self.game.result:
                self.game.end('black', 'Bạn đầu hàng')
                self.finished(announce=False)
            self.start('reset', Game(), reset_route(self.positions), from_live=from_live)
            return False
        if action in ('reset', 'clean'):
            self.start('reset', Game(), reset_route(self.positions), from_live=from_live)
            return False
        self.undo(from_live=from_live)
        return False

    def undo(self, *, from_live=False):
        if self.busy or not self.synced:
            self.feedback = 'Chờ xác nhận lại bàn cờ trước khi hoàn tác.'
            return
        if not self.game.turns or self.game.result:
            self.feedback = 'Chưa có lượt để hoàn tác.'
            return
        count = 2 if self.game.red else 1
        old = Game()
        for move in self.game.turns[:-count]:
            old.commit(move)
        steps = [
            Transfer(s.tile, s.target, s.source)
            for t in reversed(self.game.turns[-count:])
            for s in reversed(t.steps)
        ]
        self.start('undo', old, steps, from_live=from_live)

    def play(self, move, *, opponent=False, from_live=False):
        if self.quiz or not self.ready or self.game.red == opponent:
            self.feedback = 'Chờ đến lượt bạn và bàn cờ sẵn sàng.'
            return
        try:
            turn = self.game.plan(move)
        except ValueError as ex:
            self.feedback = str(ex) if opponent else explain_illegal(self.game, move)
            if not opponent:
                self.dialogue.rejected = self.command_version(), monotonic(), self.feedback
            return
        if opponent:
            # A new report during the black transfer belongs to the next reply.
            self.report = None
        else:
            if self.started is not None:
                elapsed = self._effective_thinking(monotonic())
                if not self.was_paused_this_turn and 0.5 <= elapsed <= 90.0:
                    self.think_times.append(elapsed)
            self.observation = self.observe()
            if move == self.reference():
                self.assisted.add(move)
            self.provider = ''
        self.start('turn', turn, turn.steps, from_live=from_live)

    def start(self, kind, result, steps, *, from_live=False):
        check = self.positions
        for step in steps:
            check = after(check, step)
        if kind != 'turn' and check != result.positions:
            raise ValueError('Lộ trình không khớp trạng thái đích.')
        self._cancel_thinking()
        if not from_live and (kind != 'turn' or result.red or self.live.automatic):
            self.live.cut()
        self.epoch += 1
        self.partner.cancel()
        self.dialogue.options = self.dialogue.reference = self.quiz = self.hint = self.started = None
        self.dialogue.invitation = None
        self.offered = False
        self.paused = self.paused and kind == 'turn' and not result.red
        self.pause_started = None
        self.paused_total = 0.0
        self.was_paused_this_turn = self.paused
        self.feedback = ''
        self._selection = None
        self.pending = kind, result
        self.plan = deque(steps)
        self.report_state()
        self.advance()

    def advance(self):
        if self.arm and self.arm.task is not None:
            ok = self.arm.tick()
            if ok is None:
                return
            if not ok:
                self.abort(self.arm.error)
                return
            self.positions = after(self.positions, self.plan.popleft())
        while self.plan:
            if self.arm:
                try:
                    kind, result = self.pending
                    park = len(self.plan) == 1 and (kind != 'turn' or not result.red)
                    self.arm.start(self.positions, self.plan[0], park=park)
                except ValueError as ex:
                    self.abort(str(ex))
                return
            self.positions = after(self.positions, self.plan.popleft())
        kind, result = self.pending
        self.pending = None
        self.failed = False
        if kind != 'turn':
            if kind == 'reset' and self.profile_path and (self.rounds or self.seed_rating):
                last = self.rounds[-1] if self.rounds else self.seed_rating
                self.seed_rating = {
                    'player_elo': last['player_elo'],
                    'rated_moves': last['rated_moves'],
                }
            self.game = result
            self.report = None
            self.provider = ''
            if kind == 'undo':
                self.mood.samples.clear()
                self.mood.visual_details.clear()
                self.mood.add_behavior('undo', monotonic())
            else:
                self.mood = MoodWindow()
                self.last_eval_cp = None
                self.last_eval_swing = 0.0
            self.assisted.clear()
            # Retain exactly one rating snapshot for each remaining red turn.
            del self.rounds[(len(self.game.history) + 1) // 2 :]
            self.context = self.estimate()
            self.notice(
                'Đã xếp lại bàn. Bạn đi trước.' if kind == 'reset' else 'Đã hoàn tác lượt vừa rồi.'
            )
        else:
            fen, legal = self.game.fen, self.game.legal
            self.game.commit(result)
            self.log_debug('MOVE', f'{"Đỏ" if result.red else "Đen"} {result.move} ({self.provider or "human"})')
            self.notice(
                ('Bạn   ' if result.red else 'Mây   ')
                + result.label
                + ('  ·  Chiếu!' if self.game.check and not self.game.result else '')
            )
            if result.red:
                if len(self.game.turns) == 1:
                    op = opening_name(self.game)
                    if op:
                        self.last_opening = op
                self.start_review(result.move, fen, legal)
            if self.game.result:
                self.finished()
                return
            if not result.red:
                line = reaction(self.game)
                if line:
                    self.comment(
                        line,
                        fact=move_event_fact(self.game),
                        actor='may',
                        version=self.command_version(),
                    )
        self.report_state()

    def start_review(self, move, fen, legal):
        # Analyze only committed red turns. Hints and forced replies carry no
        # independent information about player strength.
        skip = 'assisted' if move in self.assisted else 'forced' if len(legal) == 1 else ''
        self.assisted.clear()
        if skip:
            self.finish_review(move, [], skip)
        else:
            self.review = self.pool.submit(evaluate, fen, legal, None)
            self.review_version = self.command_version()

    def finish_review(self, move, scores, skip=''):
        previous = self.rounds[-1] if self.rounds else self.seed_rating
        rating = grade(previous, move, scores, skip)
        if scores and abs(scores[0][1]) < 90000:
            best_cp = float(scores[0][1])
            if getattr(self, 'last_eval_cp', None) is not None:
                self.last_eval_swing = max(-1000.0, min(1000.0, best_cp - self.last_eval_cp))
            else:
                self.last_eval_swing = 0.0
            self.last_eval_cp = best_cp
        if not rating.get('excluded'):
            loss_cp = rating.get('loss_cp')
            ch_elo = rating.get('challenge_elo') or 0
            mate_swing = bool(rating.get('mate_swing'))
            recent_think = self.think_times[-1] if self.think_times else 0.0
            baseline = (
                sum(self.think_times) / len(self.think_times) if len(self.think_times) >= 2 else 0.0
            )
            now = monotonic()
            if mate_swing or (loss_cp is not None and loss_cp >= 220):
                if baseline >= 6.0 and 0.0 < recent_think <= min(5.0, 0.45 * baseline):
                    self.mood.add_behavior('fast_blunder', now)
                else:
                    self.mood.add_behavior('blunder', now)
            elif loss_cp is not None and loss_cp <= 20 and ch_elo >= 1350:
                if baseline > 0.0 and recent_think >= 1.3 * baseline:
                    self.mood.add_behavior('slow_flow', now)
                else:
                    self.mood.add_behavior('brilliant', now)
        self.update_reply(rating)
        if not self.game.result:
            if len(self.game.turns) - self.last_appraisal_turn >= 4 and not self.live.origin:
                appraisal = player_appraisal(
                    self.game, rating, self.context['expression_hint'], role=self.role
                )
                if appraisal:
                    self.last_appraisal_turn = len(self.game.turns)
                    self.comment(
                        appraisal,
                        fact=move_event_fact(self.game, rating),
                        actor='player',
                        version=self.command_version(),
                    )
            self.think()

    def update_reply(self, rating, *, replace=False):
        if replace:
            self.rounds.pop()
        previous = self.rounds[-1] if self.rounds else None
        self.context = adapt(self.observation, rating, self.override, previous)
        self.context['grade'] = rating
        self.context['reply_due'] = not self.game.result
        self.rounds.append(self.context)
        self.mood.record_state(self.context.get('affect_state', 'balanced'), monotonic())
        self.persist_profile()
        if self.debug:
            print(
                '[Debug] ' + json.dumps(dict(turn=len(self.rounds), **self.context), ensure_ascii=False),
                flush=True,
            )
        self.report_state()

    def abort(self, message):
        self.failed = True
        self.feedback = message
        if self.pending and self.arm:
            self.arm.error = message
            self.interrupted_plan = self.pending, tuple(self.plan)
        self.pending = self.choice = self.analysis = None
        self.plan.clear()
        self.report_state()

    def _recover_arm(self):
        """Only an explicit retry may resume the unconfirmed part of a transfer."""
        recovered = self.arm.recover(self.positions)
        if not recovered and self.interrupted_plan:
            # A late fault can occur after release but before confirmation.
            pending, steps = self.interrupted_plan
            expected = after(self.positions, steps[0])
            if self.arm.recover(expected):
                self.positions = expected
                self.interrupted_plan = pending, steps[1:]
                recovered = True
        if not recovered:
            self.feedback = 'Chưa xác nhận được vị trí quân và đầu hút. Hãy kiểm tra bàn và tay máy.'
            self.say(self.feedback)
            self.report_state()
            return
        self.failed = False
        self.feedback = ''
        if self.interrupted_plan:
            pending, steps = self.interrupted_plan
            self.interrupted_plan = None
            # An unstarted Red move can be chosen again on the intact board.
            if pending[0] == 'turn' and pending[1].red and self.positions == self.game.positions:
                self.say('Bàn cờ đã khớp. Bạn chọn lại nước đi nhé.')
                self.report_state()
                return
            self.pending = pending
            self.plan = deque(steps)
            self.say('Bàn đã khớp, mình tiếp tục phần còn lại nhé.')
            self.advance()
        elif not self.game.red and not self.game.result and self.synced:
            self.think()
        else:
            self.say('Tay máy đã sẵn sàng rồi nhé.')
        self.report_state()

    def finished(self, *, announce=True):
        self.score[self.game.result] += 1
        self.profile_games += 1
        if self.game.result == 'red':
            self.profile_wins += 1
        elif self.game.result == 'black':
            self.profile_losses += 1
        else:
            self.profile_draws += 1
        self.persist_profile()
        total = sum(self.score.values())
        name = f' {self.dialogue.name}' if self.dialogue.name else ''
        self.notice(self.game.reason + ' · ' + self.status)
        if announce:
            if self.game.result == 'black' and self.game.reason == 'Bạn đầu hàng':
                line = f'Ừ, bạn đầu hàng nên ván này mình thắng nhé{name}. Lúc nào muốn làm ván mới cứ bảo mình!'
            else:
                endings = {
                    'red': (
                        f'Bạn thắng rồi{name}, ván này hay thật đấy!',
                        f'Chúc mừng{name} nha, nước cờ sắc quá!',
                    ),
                    'black': (
                        f'Ván này mình thắng rồi{name}. Làm thêm ván nữa không?',
                        'Mình thắng ván này nhé. Lúc nào muốn gỡ cứ bảo “Ván mới” nha!',
                    ),
                    'draw': (
                        f'Hòa rồi{name}, hai bên ngang tài ngang sức thật!',
                        'Cân kèo quá, chia đôi điểm ván này nhé!',
                    ),
                }
                options = endings[self.game.result]
                line = options[total % len(options)]
            self.comment(line, exact=True, version=self.command_version())
        self.report_state()

    def comment(self, line, *, invitation='', fact='', actor='', exact=False, version=None):
        if self.live.commentary:
            self.partner.note = Note(
                monotonic() + 0.45,
                line,
                invitation=invitation,
                fact=fact,
                actor=actor,
                exact=exact,
                version=version,
            )

    def think(self, *, hint=False):
        self.feedback = ''
        self.failed = False
        self.origin = self.command_version()
        self.for_hint = hint
        if hint:
            self.offered = True
            self.hint = None
        self.analysis = self.pool.submit(
            rank_moves, self.game.fen, self.game.legal, 'hard' if hint else self.context['opponent_elo']
        )

    def check_origin(self):
        if self.origin != self.command_version() or not self.synced:
            raise ValueError('Trạng thái đã thay đổi, chưa gửi lệnh.')

    def _fallback_local_move(self):
        if not self.options or self.origin != self.command_version() or not self.synced:
            return False
        if self.live.commentary and self.live.process:
            self.notice('Mạng hơi chậm nên mình tự đi nước tiếp theo cho khỏi gián đoạn nhé.', 'Mây')
        self.provider = 'local_fallback'
        self.play(self.options[0], opponent=True)
        return True

    def tick(self):
        self.live.tick()
        if not self.greeted and self.live.ready and self.ready:
            self.greeted = True
            if (
                self.live.sound
                and self.live.commentary
                and self.live.connected_at
                and self.last_conversation <= self.live.connected_at
                and not self.dialogue.sequence
                and not self.game.turns
            ):
                # The written greeting is already on screen. Leave the player
                # time to speak first. Mic activity cancels this delayed line.
                spoken_greeting = (
                    f'Chào {self.dialogue.name}, gặp lại bạn rồi! '
                    f'Lần trước bạn mở {self.last_opening}, hôm nay thử lại hay đổi bài mới đây?'
                    if self.dialogue.name and self.last_opening
                    else f'Chào {self.dialogue.name}, lại gặp nhau rồi. Bạn cầm Đỏ đi trước nhé!'
                    if self.dialogue.name
                    else 'Chào bạn, mình là Mây. Bạn cầm Đỏ, đi trước nhé!'
                )
                self.partner.note = Note(monotonic() + 1.6, spoken_greeting, shown=True)
        if self.pending:
            self.advance()
        if self.review and self.review.done():
            future, self.review = self.review, None
            if self.review_version != self.command_version():
                self.abort('Bàn đã thay đổi trong lúc phân tích.')
                return
            try:
                scores = future.result()
            except (ValueError, OSError, TimeoutError):
                scores = []
            self.finish_review(self.game.turns[-1].move, scores)
        if self.analysis and self.analysis.done():
            future, self.analysis = self.analysis, None
            try:
                self.check_origin()
                self.options = future.result()
                if self.for_hint:
                    self.hint = self.options[0]
                    self.assisted.add(self.hint)
                    self.dialogue.reference = (self.command_version(), monotonic(), self.hint)
                    move = self.game.plan(self.hint).label.replace('→', 'sang')
                    self.say(f'Thử {move} nhé. ' + advice(self.game, self.hint))
                elif self.offline:
                    self.provider = 'local'
                    self.play(self.options[0], opponent=True)
                elif not self.live.ready and not self.live.process and not self.live.wake_on_input:
                    self._fallback_local_move()
                else:
                    self.retried = False
                    self.choice = self.live.choose(self.options, 5)
            except Exception as ex:  # noqa: BLE001 - report worker failure without moving
                self.abort(str(ex))
        if self.choice and self.choice.done():
            future, self.choice = self.choice, None
            try:
                self.check_origin()
                move = future.result()
                if move not in self.game.legal or move not in self.options:
                    raise ValueError('Phản hồi không hợp lệ.')
                self.provider = 'gemini_live'
                self.play(move, opponent=True)
            except TimeoutError as ex:
                if not self.retried and self.origin == self.command_version() and self.synced:
                    self.retried = True
                    self.choice = self.live.choose(self.options, 7)
                elif not self._fallback_local_move():
                    self.abort(str(ex))
            except (RuntimeError, ValueError) as ex:
                recoverable = any(
                    token in str(ex)
                    for token in (
                        'Không kết nối',
                        'Hãy kết nối',
                        'Đã dừng Gemini Live',
                        'Mất kết nối',
                        'Hết thời gian',
                    )
                )
                if not (recoverable and self._fallback_local_move()):
                    self.abort(str(ex))
        now = monotonic()
        if self.game.red and self.ready and not self.quiz and not self.paused and self.started is None:
            self.started = now
            self.paused_total = 0.0
        obs = self.observe()
        presence = obs.get('presence', 'unknown')
        if presence == 'absent':
            if self.absent_since is None:
                self.absent_since = now
            if self.partner.note and self.partner.note.invitation:
                self.partner.cancel()
                self.offered = False
        elif presence == 'present' and self.absent_since is not None:
            away_dur = now - self.absent_since
            self.absent_since = None
            if away_dur >= 25.0:
                self.started = now if self.ready and self.game.red and not self.quiz else None
                self.paused_total = 0.0
                self.pause_started = now if self.paused else None
                self.last_conversation = now
                self.was_paused_this_turn = True
                self.log_debug('AFK', f'Quay lại sau {away_dur:.0f}s')
                if (
                    self.ready
                    and self.game.red
                    and not self.paused
                    and not self.quiz
                    and self.live.commentary
                    and not self.live.origin
                    and not self.live.queue
                ):
                    self.comment(
                        'Chào bạn quay lại nhé! Lúc nào sẵn sàng đi tiếp cứ thong thả.',
                        exact=True,
                        version=self.command_version(),
                    )
        if (
            self.game.red
            and self.ready
            and not self.paused
            and not self.quiz
            and not self.offered
            and self.absent_since is None
            and self.live.commentary
            and not self.live.origin
            and not self.live.queue
            and self.started is not None
            and now - max(self.started, self.last_conversation) >= self.nudge_delay()
        ):
            self.offered = True
            line, inv = self._build_idle_nudge(obs)
            self.log_debug('IDLE', f'{inv}: {line[:52]}')
            self.comment(line, invitation=inv, version=self.command_version())
        note = self.partner.note
        if note:
            stale = note.version is not None and note.version != self.command_version()
            if (
                stale
                or self.live.queue
                or (not note.shown and not self.live.commentary)
                or monotonic() - note.when > 8
            ):
                if note.invitation and not stale:
                    self.offered = False
                    self.last_conversation = now
                self.partner.cancel()
            elif not self.live.origin and monotonic() >= note.when:
                self.partner.cancel()
                if note.invitation and self.ready:
                    self.dialogue.invitation = self.command_version(), monotonic(), note.invitation
                if self.live.ready and self.live.sound:
                    if note.shown or note.invitation or note.exact:
                        self.live.announce(note.line, shown=note.shown)
                    else:
                        self.live.react(
                            note.fact or note.line,
                            note.line,
                            tone=self.tone(),
                            actor=note.actor,
                        )
                elif not note.shown:
                    self.notice(note.line, 'Mây')

    def close(self):
        self.live.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
