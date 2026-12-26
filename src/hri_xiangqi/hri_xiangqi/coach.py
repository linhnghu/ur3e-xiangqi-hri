"""Short, verifiable observations about the current Xiangqi position."""

from collections import defaultdict
from dataclasses import dataclass

from hri_ur3e_sim.layout import NAMES, TILES

from .game import VARIANT, rules, squares


def screen(game, src, dst):
    """Find a piece between aligned squares, e.g. the screen in a cannon capture."""
    for cell in game.board:
        if src[0] == cell[0] == dst[0]:
            lo, hi = sorted((int(src[1:]), int(dst[1:])))
            if lo < int(cell[1:]) < hi:
                return cell
        elif src[1:] == cell[1:] == dst[1:]:
            lo, hi = sorted((src[0], dst[0]))
            if lo < cell[0] < hi:
                return cell


def advice(game, move):
    """Explain an immediate consequence, leaving rule details for follow-ups."""
    src, dst = squares(move)
    if game.check:
        return reason(game, move)
    if rules.gives_check(VARIANT, game.fen, [move.lower()]):
        return 'Nước này chiếu Tướng, buộc mình phải đỡ ngay.'
    if not game.turns:
        if move in ('H3E3', 'B3E3'):
            return 'Đây là Pháo đầu. Tốt E4 làm ngòi để Pháo nhắm vào Tốt E7.'
        if move in ('B1C3', 'H1G3'):
            return f'Từ {dst}, Mã có thể bảo vệ Tốt ở giữa bàn, ngay ô E4.'
        if move in ('C4C5', 'G4G5'):
            return f'Tốt tiến lên, mở đường cho Mã bên cánh {src[0]}.'
    if dst in game.board:
        for reply in rules.legal_moves(VARIANT, game.fen, [move.lower()]):
            origin, target = squares(reply.upper())
            if target == dst:
                piece = NAMES[game.board[origin].upper()]
                return f'Nhưng nhớ tính cả nước {piece} ở {origin} ăn lại nhé.'
    return reason(game, move)


def reason(game, move):
    src, dst = squares(move)
    kind = game.board[src]
    target = game.board.get(dst)
    if kind == 'C' and target:
        pivot = screen(game, src, dst)
        return f'Pháo dùng quân ở {pivot} làm ngòi để ăn {NAMES[target.upper()]} ở {dst}.'
    if game.check:
        return 'Nước này giúp Tướng của bạn thoát chiếu.'
    if target:
        return f'Bạn ăn được {NAMES[target.upper()]} của mình ở {dst}.'
    if kind == 'C' and dst[0] == 'E':
        return (
            'Pháo vào giữa, cùng cột với hai Tướng.'
            if all(game.board.get(c) == p for c, p in [('E1', 'K'), ('E10', 'k')])
            else 'Pháo chuyển sang trục giữa bàn.'
        )
    if kind == 'N':
        file = chr((ord(src[0]) + ord(dst[0])) // 2) if abs(ord(src[0]) - ord(dst[0])) == 2 else src[0]
        row = (int(src[1:]) + int(dst[1:])) // 2 if src[0] == file else int(src[1:])
        return f'Ô {file}{row} đang trống nên Mã đi được mà không bị cản chân.'
    if kind == 'P' and int(dst[1:]) >= 6:
        return 'Tốt đã qua sông nên có thể đi ngang hoặc tiến, nhưng không được lùi.'
    if kind == 'P':
        return 'Trước khi qua sông, Tốt chỉ được tiến một bước.'
    if kind == 'B':
        return 'Tượng đi chéo hai ô và không được qua sông.'
    if kind in 'AK':
        return 'Quân này phải ở trong cung và đi từng bước ' + ('chéo.' if kind == 'A' else 'thẳng.')
    return 'Đường từ ' + src + ' tới ' + dst + ' không có quân nào cản.'


@dataclass(frozen=True)
class Puzzle:
    source: str
    answers: tuple
    capture: bool

    @classmethod
    def create(cls, game, index):
        # Use the same legal moves as the board, including check evasions.
        captures, moves = defaultdict(list), defaultdict(list)
        for move in game.legal:
            src, dst = squares(move)
            moves[src].append(dst)
            if dst in game.board:
                captures[src].append(dst)
        tasks = [cls(src, tuple(cells), True) for src, cells in sorted(captures.items())]
        tasks += [
            cls(src, tuple(cells), False)
            for src, cells in sorted(moves.items(), key=lambda item: game.board[item[0]] != 'N')
            if src not in captures
        ]
        return tasks[index % len(tasks)] if tasks else None

    def question(self, game):
        goal = 'ăn được quân ở ô nào' if self.capture else 'đi được tới ô nào'
        return f'{NAMES[game.board[self.source]]} ở {self.source} {goal}? Chạm vào ô đích hoặc đọc tên ô nhé.'

    def clue(self, game):
        src, dst = self.source, self.answers[0]
        if self.capture and game.board[src] == 'C':
            return f'Quân ở {screen(game, src, dst)} là ngòi. Nhìn tiếp phía sau nó nhé.'
        if game.board[src] == 'N':
            return 'Mã đi hình chữ L. Thử nhìn sang cột ' + dst[0] + ' nhé.'
        return f'Thử tìm ở hàng {dst[1:]}, nhớ kiểm tra xem Tướng có an toàn không nhé.'

    def answer(self, game, cell=None):
        dst = cell or self.answers[0]
        if dst not in self.answers:
            if (
                self.capture
                and game.board[self.source] == 'C'
                and any(dst == screen(game, self.source, a) for a in self.answers)
            ):
                return f'{dst} là ngòi đấy. Phía sau nó còn quân nào nữa?'
            return f'Chưa phải {dst}. ' + self.clue(game)
        return (f'Đúng rồi, {dst}! ' if cell else f'Một đáp án là {dst}. ') + reason(
            game, self.source + dst
        )


def recall(game, red, capture=False):
    who = 'Bạn' if red else 'Mình'
    for turn in reversed(game.turns):
        if turn.red != red:
            continue
        if capture:
            if len(turn.steps) == 1:
                return f'{who} không ăn quân nào trong nước vừa rồi.'
            taken = turn.steps[0]
            return f'{who} vừa ăn {NAMES[TILES[taken.tile].upper()]} ở {taken.source}.'
        return f'{who} vừa đi ' + turn.label.replace('→', 'sang') + '.'
    return f'{who} chưa đi nước nào.'


def recap(game):
    if not game.turns:
        return 'Bàn vẫn ở thế khai cuộc, bạn cầm Đỏ.'
    captures = [t for t in game.turns if len(t.steps) > 1]
    red = sum(t.red for t in captures)
    line = f'Sau {len(game.turns)} nước, bạn ăn {red} quân, mình ăn {len(captures) - red} quân.'
    if game.result:
        return (
            line
            + ' '
            + {'red': 'Bạn thắng!', 'black': 'Mình thắng ván này.', 'draw': 'Ván này hòa.'}[game.result]
        )
    return line + ' ' + recall(game, game.turns[-1].red)


def board_context(game):
    """Summarize phase and material balance from the confirmed board state."""
    n_turns = len(game.turns)
    n_pieces = len(game.board)
    if n_turns < 10:
        phase = 'khai cuộc'
    elif n_pieces <= 14:
        phase = 'tàn cuộc'
    else:
        phase = 'trung cuộc'
    weights = {'R': 9.0, 'C': 4.5, 'N': 4.0, 'A': 2.0, 'B': 2.0, 'K': 0.0}
    red_score = black_score = 0.0
    for cell, piece in game.board.items():
        rank = int(cell[1:])
        upper = piece.upper()
        if upper == 'P':
            crossed = rank >= 6 if piece.isupper() else rank <= 5
            value = 2.0 if crossed else 1.0
        else:
            value = weights.get(upper, 0.0)
        if piece.isupper():
            red_score += value
        else:
            black_score += value
    diff = red_score - black_score
    if abs(diff) < 1.5:
        balance = 'Hai bên đang khá cân quân'
    elif diff > 0:
        balance = 'Người chơi (Đỏ) đang nhỉnh hơn về lực lượng'
    else:
        balance = 'Mây (Đen) đang dẫn nhẹ về lực lượng'
    return {'phase': phase, 'balance': balance, 'diff': round(diff, 1)}


def board_tactics(game):
    """Deterministic engine-verified captures, checks, and threats for LLM grounding (<1 ms)."""
    if game.result or not game.red:
        return {'captures': [], 'checks': [], 'threats': []}
    piece_rank = {'K': 100, 'R': 9, 'C': 5, 'N': 4, 'A': 2, 'B': 2, 'P': 1}
    cap_items = []
    checks = []
    for move in game.legal:
        src, dst = squares(move)
        mover_code = game.board.get(src, '')
        if not mover_code:
            continue
        mover_name = NAMES[mover_code.upper()]
        if dst in game.board:
            victim_code = game.board[dst]
            victim_name = NAMES[victim_code.upper()]
            extra = ''
            if mover_code == 'C':
                pivot = screen(game, src, dst)
                if pivot:
                    extra = f', ngòi {pivot}'
            label = f'{mover_name} {src} ăn {victim_name} {dst} ({move}{extra})'
            cap_items.append((piece_rank.get(victim_code.upper(), 0), label))
        if len(checks) < 4 and rules.gives_check(VARIANT, game.fen, [move.lower()]):
            checks.append(f'{mover_name} {src} sang {dst} chiếu ({move})')
    cap_items.sort(key=lambda item: -item[0])
    captures = [label for _, label in cap_items[:8]]

    threats = []
    if not game.check:
        parts = game.fen.split()
        if len(parts) >= 2:
            parts[1] = 'b'
            black_fen = ' '.join(parts)
            try:
                black_legal = rules.legal_moves(VARIANT, black_fen, [])
            except (ValueError, RuntimeError):
                black_legal = ()
            threat_items = []
            seen_targets = set()
            for raw_move in black_legal:
                move = raw_move.upper()
                src, dst = squares(move)
                target_code = game.board.get(dst, '')
                attacker_code = game.board.get(src, '')
                if not target_code or not target_code.isupper() or not attacker_code:
                    continue
                val = piece_rank.get(target_code, 0)
                if val < 4 and not (target_code == 'P' and int(dst[1:]) >= 6):
                    continue
                if dst in seen_targets:
                    continue
                seen_targets.add(dst)
                threat_items.append(
                    (val, f'{NAMES[target_code]} {dst} bị {NAMES[attacker_code.upper()]} {src} dọa ăn')
                )
            threat_items.sort(key=lambda item: -item[0])
            threats = [label for _, label in threat_items[:4]]
    return {'captures': captures, 'checks': checks, 'threats': threats}


def reaction(game):
    """React to confirmed events sparingly, with varied natural Vietnamese phrasing."""
    turn = game.turns[-1]
    idx = len(game.turns)
    src, dst = squares(turn.move)
    kind = NAMES[game.board[dst].upper()]
    if game.check:
        lines = (
            f'Mình đưa {kind} tới {dst}, chiếu nhé! Bạn thử tìm đường đỡ xem.',
            f'{kind} vào {dst} chiếu rồi đấy, cẩn thận nhé!',
            f'Chiếu một cái bằng {kind} ở {dst} nè.',
        )
        return lines[idx % len(lines)]
    if len(turn.steps) > 1:
        victim = NAMES[TILES[turn.steps[0].tile].upper()]
        previous = game.turns[-2]
        if len(previous.steps) > 1 and squares(previous.move)[1] == dst:
            lines = (
                f'Mình dùng {kind} ăn lại {victim} ở {dst} đấy.',
                f'Không bỏ qua đâu, {kind} ăn lại {victim} ở {dst} nhé.',
                f'Trả lễ bằng {kind} ăn lại {victim} ở {dst} nè.',
            )
            return lines[idx % len(lines)]
        lines = (
            f'{kind} của mình vừa bắt được {victim} ở {dst}.',
            f'Mình lấy {victim} ở {dst} bằng {kind} nhé.',
            f'Cho mình xin {victim} ở {dst} bằng {kind} nha.',
        )
        return lines[idx % len(lines)]
    if len(game.turns) == 2:
        if game.turns[0].move in ('H3E3', 'B3E3'):
            return f'Bạn chọn Pháo đầu à? Mình đáp lại bằng {kind} từ {src} sang {dst}.'
        return f'Mình khai cuộc bằng {kind} từ {src} sang {dst}. Đến bạn đấy!'
    if kind == 'Tốt' and int(src[1:]) == 6 and int(dst[1:]) == 5:
        lines = (
            f'Tốt của mình ở {dst} qua sông rồi đấy.',
            f'Mình cho Tốt qua sông tới {dst} nhé.',
            f'Thêm một Tốt qua sông tại {dst} nè.',
        )
        return lines[idx % len(lines)]


OPENINGS = {
    'H3E3': 'Pháo đầu',
    'B3E3': 'Pháo đầu',
    'C1E3': 'Phi Tượng cuộc',
    'G1E3': 'Phi Tượng cuộc',
    'B1C3': 'Khởi Mã cuộc',
    'H1G3': 'Khởi Mã cuộc',
    'C4C5': 'Tiên Nhân Chỉ Lộ',
    'G4G5': 'Tiên Nhân Chỉ Lộ',
    'B3D3': 'Sĩ Giác Pháo',
    'H3F3': 'Sĩ Giác Pháo',
}


def opening_name(game):
    """Identify classic Xiangqi opening from Red's first move."""
    if not game.turns:
        return ''
    return OPENINGS.get(game.turns[0].move, '')


def story_summary(game):
    """Compact (<120 chars) narrative arc for Gemini Live continuity."""
    if not game.turns:
        return ''
    parts = []
    opening = opening_name(game)
    if opening:
        parts.append(f'Mở ván {opening}')
    major_lost_red = 0
    major_lost_black = 0
    for turn in game.turns:
        if len(turn.steps) > 1:
            victim = TILES[turn.steps[0].tile]
            if victim.upper() in ('R', 'C', 'N'):
                if victim.isupper():
                    major_lost_red += 1
                else:
                    major_lost_black += 1
    if major_lost_red or major_lost_black:
        parts.append(f'đổi quân mạnh {major_lost_black}-{major_lost_red}')
    if game.check:
        if game.turns:
            mover = 'Người chơi (Đỏ)' if game.turns[-1].red else 'Mây (Đen)'
            parts.append(f'{mover} đang chiếu Tướng')
        else:
            parts.append('đang chiếu Tướng')
    elif game.turns and len(game.turns[-1].steps) > 1:
        mover = 'Người chơi (Đỏ)' if game.turns[-1].red else 'Mây (Đen)'
        taken = TILES[game.turns[-1].steps[0].tile].upper()
        parts.append(f'{mover} vừa ăn {NAMES[taken]}')
    summary = ', '.join(parts) or f'Sau {len(game.turns)} nước, nước gần nhất là {game.turns[-1].label}.'
    if len(summary) > 118:
        summary = summary[:115].rstrip(' ,') + '…'
    return summary


def move_event_fact(game, grade_entry=None):
    """Third-person, unambiguous event fact for Gemini Live (no 'Mình' or Elo/cp leaks)."""
    if not game.turns:
        return ''
    turn = game.turns[-1]
    actor = 'Người chơi (quân Đỏ)' if turn.red else 'Mây (quân Đen)'
    opponent = 'Mây' if turn.red else 'Người chơi'
    src, dst = squares(turn.move)
    kind = NAMES[game.board[dst].upper()]
    if len(turn.steps) > 1:
        victim = NAMES[TILES[turn.steps[0].tile].upper()]
        desc = f'{actor} vừa dùng {kind} từ {src} ăn {victim} ở {dst}'
    else:
        desc = f'{actor} vừa đi {kind} từ {src} sang {dst}'
    if not turn.red and len(game.turns) == 2:
        desc += ' để đáp lại nước khai cuộc của Người chơi'
    if game.check:
        desc += f', đang chiếu Tướng {opponent}'
    elif not turn.red and kind == 'Tốt' and int(src[1:]) == 6 and int(dst[1:]) == 5:
        desc += ', đưa Tốt Đen qua sông'
    if turn.red and grade_entry and not grade_entry.get('excluded'):
        loss_cp = grade_entry.get('loss_cp')
        challenge_elo = grade_entry.get('challenge_elo') or 0
        if loss_cp is not None and loss_cp <= 10 and challenge_elo >= 1350:
            desc += ' (nước đi rất sắc và chính xác)'
        elif grade_entry.get('mate_swing') or (loss_cp is not None and loss_cp >= 220):
            desc += ' (nước đi hơi mạo hiểm, để lộ sơ hở)'
    return desc + '.'


def player_appraisal(game, grade_entry, mood_hint, role='friend'):
    """Task-aware empathic commentary on notable Red moves (no Elo/cp leaks)."""
    if len(game.turns) < 3:
        return None
    turn = game.turns[-1]
    if not turn.red:
        return None
    src, dst = squares(turn.move)
    kind = NAMES[game.board[dst].upper()]
    if game.check:
        lines = (
            'Ối, bạn chiếu Tướng rồi! Để mình tìm đường đỡ đã nhé.',
            f'{kind} vào {dst} chiếu thẳng rồi, căng thật đấy!',
        )
        return lines[len(game.turns) % len(lines)]
    if len(turn.steps) > 1:
        victim_code = TILES[turn.steps[0].tile].upper()
        if victim_code in ('R', 'C', 'N'):
            victim = NAMES[victim_code]
            lines = (
                f'Ôi mất {victim} ở {dst} rồi, nước này bạn đánh rát ghê!',
                f'Bạn bắt gọn {victim} ở {dst} bằng {kind} rồi, hay đấy.',
            )
            return lines[len(game.turns) % len(lines)]
    if not grade_entry or grade_entry.get('excluded'):
        return None
    loss_cp = grade_entry.get('loss_cp')
    challenge_elo = grade_entry.get('challenge_elo') or 0
    if loss_cp is not None and loss_cp <= 10 and challenge_elo >= 1350:
        if role == 'coach':
            return f'Nước {kind} {src} sang {dst} rất chuẩn đấy, giữ được thế chủ động!'
        return f'Nước {kind} ở {dst} sắc thật, bạn nhìn ra điểm hay quá.'
    if grade_entry.get('mate_swing') or (loss_cp is not None and loss_cp >= 220):
        if mood_hint == 'buon' or role == 'coach':
            return 'Nước này hơi mạo hiểm chút, để xem thế cờ xoay chuyển sao nhé, cứ thoải mái chơi tiếp.'
        if role == 'rival':
            return f'Ôi, nước {kind} ở {dst} mở kẽ hở rồi đấy, cẩn thận kẻo mình tranh thủ nha!'
        return f'Nước {kind} ở {dst} hơi phiêu một chút, để xem ván này lật thế nào nhé.'
    return None


def _count_between(board, src, dst):
    """Count intervening pieces on the same rank or file, or None if not collinear."""
    f1, r1 = ord(src[0]), int(src[1:])
    f2, r2 = ord(dst[0]), int(dst[1:])
    if f1 == f2:
        lo, hi = sorted((r1, r2))
        return sum(1 for c in board if ord(c[0]) == f1 and lo < int(c[1:]) < hi)
    if r1 == r2:
        lo, hi = sorted((f1, f2))
        return sum(1 for c in board if int(c[1:]) == r1 and lo < ord(c[0]) < hi)
    return None


def explain_illegal(game, move):
    """Specific, friendly rule-based repair explanation for an illegal Red move."""
    if not move:
        return 'Nước này chưa hợp lệ. Bạn thử chọn một quân đỏ để xem các ô có thể đi nhé.'
    try:
        src, dst = squares(move)
    except ValueError:
        return 'Tọa độ này chưa hợp lệ, bàn cờ đi từ A1 đến I10 nhé.'
    piece = game.board.get(src)
    if not piece:
        return f'Ô {src} đang trống, bạn đọc lại ô có quân Đỏ giúp mình nhé.'
    if not piece.isupper():
        return f'Quân ở {src} là quân Đen của mình mà, bạn chọn quân Đỏ nhé!'
    target = game.board.get(dst)
    if target and target.isupper():
        return f'Ô {dst} đang có quân Đỏ của bạn đứng rồi.'
    f1, r1 = ord(src[0]), int(src[1:])
    f2, r2 = ord(dst[0]), int(dst[1:])
    df, dr = abs(f2 - f1), abs(r2 - r1)
    if piece == 'P':
        if r2 < r1:
            return f'Tốt ở {src} không được đi lùi đâu nhé.'
        if r1 <= 5 and f1 != f2:
            return f'Tốt ở {src} chưa qua sông nên chỉ tiến thẳng một bước được thôi.'
    elif piece == 'R' and (f1 == f2 or r1 == r2):
        blocker = screen(game, src, dst)
        if blocker:
            return f'Xe ở {src} bị quân ở {blocker} cản đường, chưa đi tới {dst} được.'
    elif piece in ('K', 'A') and not ('D' <= dst[0] <= 'F' and 1 <= r2 <= 3):
        return f'{NAMES[piece]} không được ra ngoài cung.'
    elif piece == 'K' and df and dr:
        return 'Tướng chỉ đi ngang hoặc dọc một ô, không đi chéo.'
    elif piece == 'C' and not target:
        blocker = screen(game, src, dst)
        if blocker:
            return f'Pháo ở {src} bị cản ở {blocker}. Chỉ khi ăn quân mới được nhảy qua ngòi.'
    elif piece == 'C' and target:
        between = _count_between(game.board, src, dst)
        if between is not None and between != 1:
            return 'Pháo muốn ăn quân thì ở giữa cần đúng một quân làm ngòi nhé.'
    elif piece == 'N' and ((df == 2 and dr == 1) or (df == 1 and dr == 2)):
        leg = f'{chr((f1 + f2) // 2)}{r1}' if df == 2 else f'{src[0]}{(r1 + r2) // 2}'
        if leg in game.board:
            return f'Mã ở {src} đang bị cản chân ở {leg} nên chưa nhảy sang {dst} được.'
    elif piece == 'B' and df == 2 and dr == 2 and r2 > 5:
        return 'Tượng chỉ đi chéo hai ô bên phần sân nhà, không qua sông được đâu.'
    elif piece == 'B' and df == dr == 2:
        eye = f'{chr((f1 + f2) // 2)}{(r1 + r2) // 2}'
        if eye in game.board:
            return f'Tượng ở {src} bị cản mắt tại {eye}.'
    if game.check or rules.gives_check(VARIANT, game.fen, []):
        return 'Đi nước đó thì Tướng Đỏ vẫn đang bị chiếu mất rồi, bạn thử che hoặc chạy Tướng xem.'
    # Check if the geometry itself is valid but the move exposes the King or facing generals.
    if (
        (piece == 'R' and _count_between(game.board, src, dst) == 0)
        or (piece == 'C' and _count_between(game.board, src, dst) == int(bool(target)))
        or (piece == 'N' and ((df == 2 and dr == 1) or (df == 1 and dr == 2)))
        or (piece == 'B' and df == 2 and dr == 2 and r2 <= 5 and f'{chr((f1 + f2) // 2)}{(r1 + r2) // 2}' not in game.board)
        or (piece == 'P' and ((r2 - r1 == 1 and df == 0) or (r1 >= 6 and r2 == r1 and df == 1)))
        or (piece == 'A' and df == 1 and dr == 1 and 'D' <= dst[0] <= 'F' and 1 <= r2 <= 3)
        or (piece == 'K' and df + dr == 1 and 'D' <= dst[0] <= 'F' and 1 <= r2 <= 3)
    ):
        return 'Đi nước đó sẽ khiến Tướng Đỏ bị chiếu hoặc lộ mặt Tướng mất rồi.'
    return f'Nước từ {src} sang {dst} chưa hợp lệ, bạn thử chọn một quân Đỏ để xem các ô đi được nhé.'
