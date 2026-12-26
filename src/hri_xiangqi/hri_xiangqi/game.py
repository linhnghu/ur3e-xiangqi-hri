"""Xiangqi rules, notation and materialized disc placement."""

import atexit
import os
import re
import subprocess
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from random import triangular
from threading import Lock, Thread
from time import monotonic
from uuid import uuid4

import pyffish as rules

from hri_ur3e_sim.layout import NAMES, TILES, Transfer, after

from .adaptation import MAX_ELO, MIN_ELO, challenge, clamp, expected, quality

VARIANT = 'xiangqi'
INITIAL = rules.start_fen(VARIANT)
CELL = r'[A-I](?:10|[1-9])'
PAIR = re.compile(f'({CELL})({CELL})')
_HISTORY_BY_FEN = OrderedDict()
_HISTORY_LOCK = Lock()


def _remember_history(fen, initial_fen, history):
    with _HISTORY_LOCK:
        _HISTORY_BY_FEN[fen] = (initial_fen, tuple(history))
        _HISTORY_BY_FEN.move_to_end(fen)
        while len(_HISTORY_BY_FEN) > 256:
            _HISTORY_BY_FEN.popitem(last=False)


def _lookup_history(fen):
    with _HISTORY_LOCK:
        return _HISTORY_BY_FEN.get(fen)


def squares(move):
    match = PAIR.fullmatch(move)
    if not match:
        raise ValueError('Tọa độ từ A1 đến I10.')
    return match.groups()


def describe(piece, move, capture=False):
    a, b = squares(move)
    verb = 'ăn ở' if capture else '→'
    return f'{NAMES[piece.upper()]} {a} {verb} {b}'


def reset_route(positions):
    """Return displaced discs, using their own rack slot to break cycles."""
    route = []
    while any(tile != loc for tile, loc in positions.items()):
        occupied = set(positions.values())
        tile = next((t for t in positions if t not in occupied), None)
        if tile is None:
            tile = next(t for t, loc in positions.items() if loc != t)
            step = Transfer(tile, positions[tile], '@' + tile)
        else:
            step = Transfer(tile, positions[tile], tile)
        positions = after(positions, step)
        route.append(step)
    return route


@dataclass(frozen=True)
class Turn:
    move: str
    red: bool
    label: str
    steps: tuple


class Game:
    def __init__(self):
        self.id = uuid4().hex
        self.positions = {t: t for t in TILES}
        self.history = []
        self.turns = []
        self.result = ''
        self.reason = ''
        self.refresh()

    @property
    def version(self):
        return (self.id, len(self.history), self.result)

    def refresh(self):
        args = VARIANT, INITIAL, self.history
        self.fen = rules.get_fen(*args)
        _remember_history(self.fen, INITIAL, self.history)
        self.red = self.fen.split()[1] == 'w'
        self.legal = tuple(m.upper() for m in rules.legal_moves(*args))
        self.check = rules.gives_check(*args)
        self.at = {loc: t for t, loc in self.positions.items() if not loc.startswith('@')}
        self.board = {cell: TILES[t] for cell, t in self.at.items()}
        if not self.legal:
            self.end('black' if self.red else 'red', 'Chiếu bí' if self.check else 'Hết nước đi')
            return
        for ending in (rules.is_immediate_game_end, rules.is_optional_game_end):
            done, value = ending(*args)
            if done:
                result = 'draw' if not value else ('red' if (value > 0) == self.red else 'black')
                self.end(result, 'Theo luật kết thúc ván')
                return
        if all(rules.has_insufficient_material(*args)):
            self.end('draw', 'Không đủ quân để chiếu bí')

    def end(self, result, reason):
        self.result, self.reason, self.legal = result, reason, ()

    def notation(self):
        # Use WXF file numbers from the mover's right (red file 2 = H).
        return {
            rules.get_san(VARIANT, self.fen, m.lower(), False, rules.NOTATION_XIANGQI_WXF): m
            for m in self.legal
        }

    def plan(self, move):
        if self.result or move not in self.legal:
            raise ValueError('Nước này không hợp lệ. Hãy chọn một điểm được đánh dấu.')
        src, dst = squares(move)
        steps = []
        if dst in self.at:
            taken = self.at[dst]
            steps.append(Transfer(taken, dst, '@' + taken))
        steps.append(Transfer(self.at[src], src, dst))
        return Turn(move, self.red, describe(self.board[src], move, dst in self.at), tuple(steps))

    def commit(self, turn):
        if self.plan(turn.move) != turn:
            raise ValueError('Bàn đã thay đổi.')
        positions = self.positions
        for step in turn.steps:
            positions = after(positions, step)
        self.positions = positions
        self.history.append(turn.move.lower())
        self.turns.append(turn)
        self.refresh()

    def snapshot(self):
        return {
            'id': self.id,
            'revision': len(self.history),
            'fen': self.fen,
            'board': self.board,
            'turn': None if self.result else 'red' if self.red else 'black',
            'check': self.check,
            'result': self.result,
            'reason': self.reason,
            'recent': [
                {'side': 'red' if m.red else 'black', 'move': m.move, 'label': m.label}
                for m in self.turns[-4:]
            ],
        }


def complete_ranking(lines, legal, count):
    """Never combine unfinished MultiPV rows with scores from another depth."""
    rows = {}
    for line in lines:
        match = re.search(r'\bdepth (\d+) .*?multipv (\d+) score (cp|mate) (-?\d+).*? pv (\w+)', line)
        if not match or 'bound' in line:
            continue
        depth, index, kind, value, move = match.groups()
        move, value = move.upper(), int(value)
        if move not in legal:
            continue
        if kind == 'mate':
            value = (1 if value > 0 else -1) * (100000 - abs(value))
        rows.setdefault(int(depth), {})[int(index)] = (move, value)
    for depth in sorted(rows, reverse=True):
        group = rows[depth]
        if len(group) == count and len({m for m, _ in group.values()}) == count:
            return sorted(group.values(), key=lambda item: -item[1])
    raise ValueError('Chưa phân tích đủ các nước hợp lệ.')


def _find_engine_binary():
    binary = Path(os.environ.get('XQ_RUNTIME', '.xiangqi')) / 'engine/usr/games/fairy-stockfish'
    if not binary.is_file():
        binary = Path('/usr/games/fairy-stockfish')
    if not binary.is_file():
        raise ValueError('Thiếu Fairy-Stockfish. Chạy lại trình cài đặt.')
    return binary


def position_command(fen, history=None):
    """Prefer full move history so UCI search detects repetitions at ply >= 2."""
    if history is not None:
        moves = [m.lower() for m in history]
        if moves and rules.get_fen(VARIANT, INITIAL, moves) == fen:
            return f'position fen {INITIAL} moves ' + ' '.join(moves)
        return f'position fen {fen}'
    recorded = _lookup_history(fen)
    if recorded and recorded[1]:
        initial_fen, moves = recorded
        if rules.get_fen(VARIANT, initial_fen, list(moves)) == fen:
            return f'position fen {initial_fen} moves ' + ' '.join(moves)
    return f'position fen {fen}'


class _PersistentEngine:
    """Keep one UCI engine warm across turns to reuse hash tables and avoid spawn jitter."""

    def __init__(self):
        self._lock = Lock()
        self._proc = None
        self._binary = None
        self._queue = None
        self._reader = None

    def _start(self, binary):
        if self._proc is not None and self._proc.poll() is None and self._binary == binary:
            return
        self._kill()
        self._binary = binary
        self._queue = Queue()
        proc = subprocess.Popen(
            [str(binary)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
            stderr=subprocess.DEVNULL,
        )
        self._proc = proc
        queue = self._queue

        def pump():
            try:
                for line in proc.stdout:
                    queue.put(line)
            finally:
                queue.put(None)

        self._reader = Thread(target=pump, daemon=True)
        self._reader.start()
        self._send(
            'uci\nsetoption name UCI_Variant value xiangqi\n'
            'setoption name Hash value 64\nisready\n'
        )
        self._wait_for('readyok', 3.0, 'Bộ phân tích chưa sẵn sàng.')

    def _send(self, text):
        if self._proc is None or self._proc.stdin is None:
            raise ValueError('Bộ phân tích chưa khởi động.')
        self._proc.stdin.write(text)
        self._proc.stdin.flush()

    def _wait_for(self, prefix, timeout, error_message):
        deadline = monotonic() + timeout
        collected = []
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                self._kill()
                raise TimeoutError(error_message)
            try:
                line = self._queue.get(timeout=remaining)
            except Empty as ex:
                self._kill()
                raise TimeoutError(error_message) from ex
            if line is None:
                self._kill()
                raise ValueError('Bộ phân tích dừng đột ngột.')
            if line.startswith(prefix):
                return collected
            collected.append(line)

    def search(self, binary, pos_cmd, legal, count, depth, ms):
        roots = ' '.join(legal).lower()
        with self._lock:
            self._start(binary)
            while not self._queue.empty():
                try:
                    if self._queue.get_nowait() is None:
                        self._kill()
                        self._start(binary)
                        break
                except Empty:
                    break
            try:
                self._send(f'setoption name MultiPV value {count}\nisready\n')
                self._wait_for('readyok', 2.0, 'Bộ phân tích chưa sẵn sàng.')
                self._send(f'{pos_cmd}\ngo depth {depth} movetime {ms} searchmoves {roots}\n')
                raw = self._wait_for('bestmove', ms / 1000 + 2.0, 'Hết thời gian phân tích bàn cờ.')
            except (BrokenPipeError, OSError) as ex:
                self._kill()
                raise ValueError('Mất kết nối tới Fairy-Stockfish.') from ex
        return [line for line in raw if 'multipv' in line]

    def new_game(self):
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                try:
                    self._send('ucinewgame\nisready\n')
                    self._wait_for('readyok', 2.0, 'Bộ phân tích chưa sẵn sàng.')
                except (OSError, TimeoutError, ValueError):
                    self._kill()

    def _kill(self):
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin:
                proc.stdin.write('quit\n')
                proc.stdin.flush()
                proc.wait(timeout=0.3)
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=0.5)
            if proc.stdin:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()

    def close(self):
        with self._lock:
            self._kill()


_ENGINE = _PersistentEngine()
atexit.register(_ENGINE.close)


def close_engine():
    _ENGINE.close()


def evaluate(fen, legal, elo=None, *, history=None):
    """A fixed reference search for grading, a scaled search for the opponent."""
    binary = _find_engine_binary()
    if not legal:
        raise ValueError('Không còn nước hợp lệ.')
    count, depth, ms = len(legal), 7, 420
    if elo is not None:
        strength = (elo - MIN_ELO) / (MAX_ELO - MIN_ELO)
        depth, ms = 4 + round(9 * strength), 140 + round(510 * strength)
        if elo >= 2100:
            count = min(count, 4)
    lines = _ENGINE.search(binary, position_command(fen, history), legal, count, depth, ms)
    return complete_ranking(lines, legal, count)


def candidates(scores, elo, *, variation=0):
    """Choose a narrow quality band before Gemini or the local player picks a move."""
    best = scores[0][1]
    if elo == MAX_ELO or best <= -90000:
        return [scores[0][0]]
    if elo >= 2100:
        return [move for move, value in scores if best - value <= (MAX_ELO - elo) / 25][:3]
    # A low Elo allows mistakes, never an avoidable forced loss by mate.
    safe = [(m, value) for m, value in scores if value > -90000]
    if best > 90000:
        return [m for m, value in safe if value > 90000][:3]
    goal = expected(clamp(elo + variation), challenge(scores))
    nearby = [(m, value) for m, value in safe if best - value <= 470]

    def deviation(item):
        return abs(quality(best - item[1]) - goal)

    nearby.sort(key=deviation)
    limit = deviation(nearby[0]) + 0.09
    return [item[0] for item in nearby[:3] if deviation(item) <= limit]


def rank_moves(fen, legal, level, *, history=None):
    """Retain named presets for callers asking for a hint or a standalone search."""
    elo = {'hard': MAX_ELO, 'normal': 1200, 'easy': 800}.get(level, level)
    scores = evaluate(fen, legal, elo, history=history)
    return candidates(scores, elo, variation=triangular(-120, 120, 0))
