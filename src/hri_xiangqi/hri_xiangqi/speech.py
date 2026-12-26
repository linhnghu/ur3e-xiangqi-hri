"""Only a complete and unambiguous player request can move a disc."""

import itertools
import re
from concurrent.futures import Future
from time import monotonic

from hri_live_voice.live_session import LiveSession, Selection
from hri_live_voice.player import (
    ACTIONS,
    DISCUSSION,
    NUMBERS,
    direct_reference,
    level_request,
    normalize,
    reported_mood,
)
from hri_ur3e_sim.layout import NAMES

from .coach import (
    board_context,
    board_tactics,
    explain_illegal,
    reason,
    recall,
    screen,
    story_summary,
)
from .game import CELL, PAIR, squares

PIECES = dict(zip(['xe', 'ma', 'tuong', 'si', 'voi', 'phao', 'tot', 'chot', 'soai'], 'RHKAECPPK'))
RED_FILES = dict(zip('123456789', 'IHGFEDCBA'))
DIRECTION = {'tien': '+', 'tan': '+', 'len': '+', 'binh': '=', 'ngang': '=', 'thoai': '-', 'lui': '-'}
LETTERS = {
    'a': 'A',
    'b': 'B',
    'be': 'B',
    'c': 'C',
    'ce': 'C',
    'd': 'D',
    'de': 'D',
    'e': 'E',
    'f': 'F',
    'ep': 'F',
    'g': 'G',
    'gie': 'G',
    'h': 'H',
    'hat': 'H',
    'i': 'I',
}


def text_form(text):
    accented_four = re.sub(r'\btư\b', '4', text, flags=re.IGNORECASE)
    accented_four = re.sub(r'\bxê\b', 'c', accented_four, flags=re.IGNORECASE)
    raw = normalize(accented_four).rstrip('.,?!…')
    raw = ' '.join({**NUMBERS, 'muoi': '10', 'tu': 'tu'}.get(w, w) for w in raw.split())
    col_pat = r'a|be?|ce?|de?|e|f|ep|g|gie|h|hat|i'
    raw = re.sub(
        rf'\b(?:o)?({col_pat}) tu\b(?! (?:o )?(?:{col_pat})(?:10|[1-9]|\b))',
        lambda m: LETTERS[m[1]] + '4',
        raw,
    )
    raw = re.sub(
        rf'\b(?:o)?({col_pat}) ?(10|[1-9])\b',
        lambda m: LETTERS[m[1]] + m[2],
        raw,
    )
    return raw


def coordinates(text):
    raw = text_form(text)
    raw = PAIR.sub(r'\1 \2', raw.upper())
    return re.findall(rf'\b{CELL}\b', raw)


def _directional_pair(text, cells):
    """Only an explicit relation gives two mentioned squares a direction."""
    if len(cells) != 2:
        return None
    a, b = cells
    raw = PAIR.sub(r'\1 \2', text_form(text).upper()).lower()
    match = re.search(rf'\b{a.lower()}\b(.*?)\b{b.lower()}\b(.*)', raw)
    if not match:
        return None
    middle, tail = (part.strip() for part in match.groups())
    if re.search(r'\bbi\b', middle) and re.match(r'(?:co )?(?:an|bat|xoi|dop)\b', tail):
        return b + a
    if not middle and re.search(r'\b(?:so sanh|nao|khac nhau|hon)\b', raw):
        return None
    if not middle or re.fullmatch(
        r'(?:(?:co|di|co the|duoc|nen) )*(?:sang|toi|den|an|xoi|bat|dop|->|→|-)'
        r'(?: (?:duoc|con|quan|o|tai|xe|ma|ngua|phao|tot|chot|si|tuong|den|do))*', middle
    ):
        return a + b
    return None


def discussed(game, text):
    if not game.red or game.result:
        return ''
    cells = coordinates(text)
    if len(cells) == 2:
        move = _directional_pair(text, cells)
        if not move:
            return ''
        cells = squares(move)
        if move not in game.legal:
            return f'KHÔNG HỢP LỆ ({move}): ' + explain_illegal(game, move)
        if move in ('H3E3', 'B3E3') and not game.turns:
            return f'HỢP LỆ ({move}): Pháo {cells[0]} sang E3 là Pháo đầu. Pháo vào trung lộ, cùng cột với Tướng đen.'
        return f'HỢP LỆ ({move}): ' + game.plan(move).label.replace('→', 'sang') + '. ' + reason(game, move)
    if len(cells) == 1:
        cell = cells[0]
        piece = game.board.get(cell)
        if not piece:
            return f'Ô {cell} hiện đang trống.'
        if piece.islower():
            attackers = []
            for move in game.legal:
                src, dst = squares(move)
                if dst == cell:
                    src_p = game.board[src]
                    pivot = f', ngòi {screen(game, src, dst)}' if src_p == 'C' and screen(game, src, dst) else ''
                    attackers.append(f'{NAMES[src_p]} {src} ({move}{pivot})')
            base = f'Ô {cell} là {NAMES[piece.upper()]} Đen của Mây.'
            if attackers:
                return base + ' Đỏ có nước ăn HỢP LỆ: ' + ', '.join(attackers[:4]) + '.'
            return base + ' Hiện Đỏ chưa có nước hợp lệ nào ăn được ô này.'
        caps, quiets = [], []
        for move in game.legal:
            src, dst = squares(move)
            if src != cell:
                continue
            if dst in game.board:
                pivot = f', ngòi {screen(game, src, dst)}' if piece == 'C' and screen(game, src, dst) else ''
                caps.append(f'ăn {NAMES[game.board[dst].upper()]} {dst} ({move}{pivot})')
            else:
                quiets.append(dst)
        parts = [f'Ô {cell} là {NAMES[piece]} Đỏ.']
        if caps:
            parts.append('Nước ăn quân HỢP LỆ: ' + ', '.join(caps[:4]) + '.')
        if quiets:
            parts.append('Các ô đi hợp lệ khác: ' + ', '.join(quiets[:6]) + '.')
        elif not caps:
            parts.append('Quân này hiện chưa có nước đi hợp lệ nào.')
        return ' '.join(parts)
    plain = normalize(text)
    if re.search(r'\b(?:an|bat|chieu|doa|nguy hiem)\b', plain):
        tac = board_tactics(game)
        parts = []
        if tac['captures']:
            parts.append('Nước ăn quân HỢP LỆ của Đỏ: ' + '; '.join(tac['captures'][:4]) + '.')
        else:
            parts.append('Hiện Đỏ chưa có nước ăn quân nào.')
        if tac['threats']:
            parts.append('Quân Đỏ đang bị dọa: ' + '; '.join(tac['threats'][:2]) + '.')
        return ' '.join(parts)
    return ''


def requested_piece(word, text):
    if word == 'tuong' and re.search(r'\btượng\b', text.casefold()):
        return 'E'
    return PIECES.get(word)


def requested_pieces(word, text, *, spoken=False):
    """Return candidate WXF piece letters in priority order, resolving unaccented 'tuong'."""
    if word != 'tuong':
        kind = PIECES.get(word)
        return (kind,) if kind else ()
    lowered = text.casefold()
    if re.search(r'\btượng\b', lowered):
        return ('E', 'K') if spoken else ('E',)
    if re.search(r'\btướng\b', lowered):
        return ('K', 'E') if spoken else ('K',)
    return ('E', 'K')


def choice(choices):
    if len(choices) > 1:
        return 'which', tuple(sorted(choices))
    return 'move', next(iter(choices), None)


def choose_source(choices, raw):
    """Resolve a short second turn against offered legal sources or destinations."""
    sources = [squares(m)[0] for m in choices]
    dests = [squares(m)[1] for m in choices]
    same_source = len(set(sources)) == 1
    side = re.fullmatch(r'(?:(?:di|con|quan|ben|o|chon|lay|cai|an) )*(trai|phai)', raw)
    if side and len(choices) == 2:
        keys = dests if same_source else sources
        if keys[0][0] != keys[1][0]:
            ordered = sorted(choices, key=lambda m: squares(m)[1][0] if same_source else squares(m)[0][0])
            return 'move', ordered[side[1] == 'phai']
    cell = re.fullmatch(rf'(?:(?:con|quan|o|chon|lay|an|sang|toi|den) )*({CELL})', text_form(raw))
    if cell:
        matches = [m for m in choices if cell[1] in squares(m)]
        if matches:
            return choice(matches)


def ask_source(game, choices):
    sources = [squares(m)[0] for m in choices]
    dests = [squares(m)[1] for m in choices]
    if len(set(sources)) == 1:
        src = sources[0]
        kind = NAMES[game.board[src]]
        verb = 'ăn quân ở' if all(d in game.board for d in dests) else 'đi tới'
        return f'Bạn muốn {kind} {src} {verb} ô nào, ' + ' hay '.join(dests) + '?'
    kinds = {game.board[c] for c in sources}
    if len(kinds) == 1:
        kind = NAMES[game.board[sources[0]]]
        if len(sources) == 2 and sources[0][0] != sources[1][0]:
            return f'Bạn chọn {kind} bên trái ở {sources[0]} hay bên phải ở {sources[1]}?'
        return f'Bạn chọn {kind} ở ô nào, ' + ' hay '.join(sources) + '?'
    opts = [f'{NAMES[game.board[c]]} ở {c}' for c in sources]
    return 'Bạn muốn đi ' + ' hay '.join(opts) + '?'


def sound_request(raw):
    """Match a whole request so questions about the speaker do not toggle it."""
    polite = re.fullmatch(r'(?:co the )?(.+) duoc khong|co the (.+) khong', raw)
    if polite:
        raw = polite[1] or polite[2]
    if raw in ('noi qua loa', 'noi bang giong noi', 'tra loi bang giong noi', 'noi thanh tieng'):
        return True
    if raw in ('chi nhan tin', 'chi nhan tin thoi', 'chi tra loi bang chu', 'chi tra loi bang chu thoi'):
        return False
    request = re.fullmatch(
        r'(bat|mo|tat)(?: lai)? (?:loa|tieng|am thanh|giong noi)'
        r'(?: cua (?:may|ban))?(?: lai| len| lai len)?(?: di| nhe| nha| voi| nao)*',
        raw,
    )
    if request:
        return request[1] != 'tat'


_NON_COMMAND_DISCUSSION = re.compile(
    r'\b(?:neu|gia su|dung|khong|ko|chua|hoac|hay la|thi sao|tai sao|vi sao|co nen|co tot|lieu|sao lai)\b'
)


def reference_request(raw, plain, is_question=False):
    """Parse natural Vietnamese commands to play a previously hinted/suggested move."""
    if plain.startswith('tro chuyen '):
        return False
    text = raw
    polite = re.fullmatch(r'(?:co the )?(.+?) duoc khong|co the (.+?) khong', text)
    if polite:
        text = polite[1] or polite[2]
    elif is_question:
        if re.fullmatch(r'(.+?) (?:nhe|nha|duoc chua|nhi|a)', plain):
            text = re.sub(r' (?:nhe|nha|duoc chua|nhi|a)$', '', text)
        else:
            return False
    if _NON_COMMAND_DISCUSSION.search(text):
        return False
    cleaned = re.sub(
        r'^(?:(?:may oi|may|ban|robot oi|u|um|ok|duoc|roi|vay thi|the thi|vay|the|hay|cu|'
        r'lam on|nho ban|nho may|nho|cho minh|cho toi|minh|toi|to|em) )+',
        '',
        text.strip(),
    )
    cleaned = re.sub(r'\b(?:giup|cho|ho) (?:toi|minh|to|em)\b', '', cleaned)
    cleaned = re.sub(
        r'(?: (?:giup|ho|cho)(?: minh| toi| to| em))?'
        r'(?: (?:di|nhe|nha|voi|luon|thoi|nao|a|may oi|may|ban oi))+$',
        '',
        cleaned.strip(),
    )
    cleaned = ' '.join(cleaned.split())
    if not cleaned:
        return False
    normalized_ref = cleaned.replace('nhu may goi y', 'nhu ban goi y')
    if direct_reference(normalized_ref):
        return True
    return bool(
        re.fullmatch(
            r'(?:danh|di|dat|choi|chon|chot|thuc hien|chuyen)(?: luon)?(?: quan)? '
            r'(?:nuoc (?:do|day|ay|nay|vua goi y|vua roi|vua noi|may goi y|may vua goi y|'
            r'ban goi y|ban vua goi y)|'
            r'vao do|(?:vao )?o (?:do|day|ay)|'
            r'theo (?:goi y|nuoc do|nuoc day|nuoc nay|y may|y ban)|'
            r'nhu (?:ban|may) (?:goi y|vua goi y|noi|bao|vua noi))',
            cleaned,
        )
    )


def _mentioned_moves(game, text):
    """Collect legal moves, allowing the verified cannon screen between two cells."""
    if not text or not game.red:
        return set()
    raw = PAIR.sub(r'\1 \2', text_form(text).upper())
    refs = list(re.finditer(rf'\b{CELL}\b', raw))
    found = set()
    for first, second in itertools.pairwise(refs):
        pair = _directional_pair(raw[first.start():], (first[0], second[0]))
        if pair in game.legal:
            found.add(pair)
    for first, middle, last in zip(refs, refs[1:], refs[2:], strict=False):
        src, pivot, dst = first[0], middle[0], last[0]
        if (game.board.get(src) == 'C' and dst in game.board and src + dst in game.legal
                and screen(game, src, dst) == pivot
                and re.search(r'\b(?:NGOI|QUA)\b', raw[first.end():middle.start()])
                and re.search(r'\b(?:AN|BAT|XOI|DOP|CHEM)\b', raw[middle.end():last.start()])):
            found.add(src + dst)
    tokens = re.findall(r'\w+', normalize(text))
    words = ' '.join({**NUMBERS, 'tu': '4'}.get(w, w) for w in tokens)
    notation = game.notation()
    for piece, file_num, direction, step in re.findall(
        r'\b(xe|ma|phao|tot|chot|tuong|voi|si) ?([1-9]) (tien|tan|len|binh|ngang|thoai|lui) ?([1-9])\b',
        words,
    ):
        moves = {notation.get(kind + file_num + DIRECTION[direction] + step)
                 for kind in requested_pieces(piece, text)}
        if len(moves.intersection(game.legal)) == 1:
            found.update(moves.intersection(game.legal))
    return found


def surrender_clean_request(raw, plain, is_question=False):
    """Parse natural Vietnamese surrender, clean, reset, and compound requests."""
    if plain.startswith('tro chuyen '):
        return None
    text = raw
    polite = re.fullmatch(r'(?:co the )?(.+?) duoc khong|co the (.+?) khong', text)
    if polite:
        text = polite[1] or polite[2]
    elif is_question:
        if re.fullmatch(r'(.+?) (?:nhe|nha|duoc chua|nhi|a)', text):
            text = re.sub(r' (?:nhe|nha|duoc chua|nhi|a)$', '', text)
        else:
            return None
    if _NON_COMMAND_DISCUSSION.search(text):
        return None
    # Strip conversational framing while preserving "lai" in "choi lai" / "xep lai".
    cleaned = re.sub(
        r'^(?:(?:may oi|may|ban|robot oi|thoi|u|um|ok|duoc|vay|the|hay|lam on|'
        r'nho ban|nho may|nho|toi muon|minh muon|to muon|em muon|'
        r'cho minh|cho toi|cho to|cho em|van nay) )+',
        '',
        text.strip(),
    )
    cleaned = re.sub(r'\b(?:giup|cho|ho) (?:toi|minh|to|em)\b', '', cleaned)
    cleaned = re.sub(
        r'(?: (?:giup|ho|cho)(?: minh| toi| to| em))?'
        r'(?: (?:di|nhe|nha|voi|luon|thoi|roi|nao|a|day|may oi|may|ban oi))+$',
        '',
        cleaned.strip(),
    )
    cleaned = ' '.join(cleaned.split())
    if not cleaned:
        return None
    if re.fullmatch(
        r'(?:(?:minh|toi|to|em) )?(?:dau hang|xin dau hang|xin thua|chiu thua|nhan thua|xin hang)'
        r'(?: van nay)?(?: roi| va| xong| tiep| luon)? '
        r'(?:don|don dep|thu don|xep|sap xep|choi|lam|danh|bat dau|reset)\b.*',
        cleaned,
    ):
        return 'surrender_reset'
    if re.fullmatch(
        r'(?:(?:minh|toi|to|em) )?(?:dau hang|xin dau hang|xin thua|chiu thua|nhan thua|xin hang)(?: van nay)?',
        cleaned,
    ) or re.fullmatch(r'(?:minh|toi|to|em) thua(?: roi| van nay)?', cleaned):
        return 'surrender'
    if re.fullmatch(
        r'(?:don|xep lai) ban(?: co)?(?: va)? choi van moi|'
        r'(?:don|don dep|thu don)(?: lai)? ban(?: co)?(?: moi)?|'
        r'(?:xep|sap xep) lai (?:ban(?: co)?|quan(?: co)?)|'
        r'xep ban(?: co)? moi|'
        r'reset ban(?: co)?',
        cleaned,
    ):
        return 'clean'
    if re.fullmatch(
        r'(?:(?:choi|lam|danh|bat dau|tao|mo|cho) )?(?:van moi|van nua|mot van moi|mot van nua)|'
        r'(?:choi|danh|lam) lai(?: (?:tu dau|van moi))?|'
        r'bat dau lai(?: tu dau)?|'
        r'reset',
        cleaned,
    ):
        return 'reset'
    return None


def pause_resume_request(raw, plain, is_question=False):
    """Parse natural Vietnamese pause ('busy/wait') and resume phrases."""
    if plain.startswith('tro chuyen '):
        return None
    text = raw
    polite = re.fullmatch(r'(?:co the )?(.+?) duoc khong|co the (.+?) khong', text)
    if polite:
        text = polite[1] or polite[2]
    elif is_question:
        if re.fullmatch(r'(.+?) (?:nhe|nha|duoc chua|nhi|a)', text):
            text = re.sub(r' (?:nhe|nha|duoc chua|nhi|a)$', '', text)
        else:
            return None
    if _NON_COMMAND_DISCUSSION.search(text.replace('tam dung', 'tam nghi')):
        return None
    cleaned = re.sub(
        r'^(?:(?:may oi|may|ban|robot oi|thoi|u|um|ok|duoc|vay|the|lam on|nho ban|nho may|'
        r'giup minh|giup toi) )+',
        '',
        text.strip(),
    )
    cleaned = re.sub(r'(?<= )(?:giup|cho|ho) (?:toi|minh|to|em)\b', '', cleaned)
    cleaned = re.sub(
        r'(?: (?:nhe|nha|voi|luon|di|nao|a|day|may oi|may|ban oi))+$',
        '',
        cleaned.strip(),
    )
    cleaned = ' '.join(cleaned.split())
    if not cleaned:
        return None
    if re.fullmatch(
        r'(?:(?:doi|cho)(?: (?:minh|toi|to|em))?(?: (?:mot |1 )?(?:chut|ti|teo|lat|phut|vai phut|giay|chut xiu)|'
        r' (?:minh|toi|to|em) (?:nghe dien thoai|ra ngoai|lam viec|di ve sinh|di lay nuoc)(?: chut| ti)?)|'
        r'(?:(?:minh|toi|to|em) )?(?:(?:hoi |dang )?ban(?: (?:mot |1 )?(?:chut|ti|lat|viec|roi))?|'
        r'co (?:chut|it) viec(?: ban)?|ra ngoai(?: chut| ti)?)|'
        r'tam (?:dung|nghi)(?: (?:mot |1 )?(?:chut|ti|lat|van co))?|'
        r'nghi tay(?: (?:mot |1 )?(?:chut|ti|lat))?)',
        cleaned,
    ):
        return 'pause'
    if re.fullmatch(
        r'(?:(?:minh|toi|to|em) )?(?:quay lai|ve|xong|san sang|tro lai)(?: roi)?|'
        r'tiep tuc(?: van co| choi)?|'
        r'danh tiep',
        cleaned,
    ):
        return 'resume'
    return None


def mood_report(text):
    """Accept a direct first-person statement, including a punctuated wake phrase."""
    plain = re.sub(r'^may oi[.!…]*\s+', '', normalize(text))
    cleaned = plain.rstrip('!.…')
    direct = re.fullmatch(
        r'(?:toi|minh|to|em) (?:dang )?(?:cam thay |thay )?(?:hoi |rat )?'
        r'(boi roi|lo lang|ngac nhien|phan khich)(?: qua| lam| roi)?', cleaned,
    )
    if direct:
        return direct[1].replace(' ', '_')
    if re.fullmatch(r'(?:toi|minh|to|em) (?:dang )?(?:cam thay |thay )?binh thuong', cleaned):
        return 'binh_thuong'
    if re.fullmatch(r'(?:toi|minh|to|em) (?:dang )?(?:cam thay |thay )?(?:hoi |rat )?met(?: qua| lam| roi)?', cleaned):
        return 'met'
    if re.fullmatch(
        r'(?:toi|minh|to|em) (?:dang )?(?:cam thay |thay )?(?:hoi |rat )?cang thang(?: qua| lam| roi)?',
        cleaned,
    ):
        return 'cang_thang'
    if re.fullmatch(r'(?:toi|minh|to|em) (?:dang )?(?:cam thay |thay )?(?:hoi |rat )?chan(?: qua| lam| roi)?', cleaned):
        return 'chan'
    return reported_mood(plain)


def classify(text, game, *, spoken=False, choices=(), selected=None):
    # Preserve the spoken file A and distinguish "dùng" from "đừng".
    cleaned = re.sub(r'^(?:(?:ừ|ừm|à|ờ|rồi|ok)[,\s]+)+', '', text.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r'[\U0001F600-\U0001F64F]+$', '', cleaned).rstrip()
    plain = normalize(re.sub(r'\bxê\b', 'c', cleaned, flags=re.IGNORECASE)).rstrip('.,?!…')
    # Live may punctuate the wake phrase as a separate sentence.
    plain = re.sub(r'^may oi[.!?…]+\s*', 'may oi ', plain)
    plain = re.sub(r' may oi$', '', plain)
    if spoken:
        plain = re.sub(r'(?<=\d)\.\s+(?=binh |tien |thoai |sang |an |bat |den )', ' ', plain)
    level = level_request(plain, '?' in text)
    if level:
        return level, None
    for request in (surrender_clean_request, pause_resume_request):
        action = request(plain, plain, '?' in text)
        if action:
            return action, None
    raw = re.sub(r'^(?:(?:may oi|may|xin|hay|ban|lam on|nho ban|toi muon|minh muon) )+', '', plain)
    raw = re.sub(r'\b(?:giup|cho|ho) (?:toi|minh)\b', '', raw)
    raw = re.sub(r'(?: (?:di|nhe|nha|voi|luon))+$', '', raw.strip())
    raw = ' '.join(raw.split())
    if re.fullmatch(
        r'(?:(?:xin|cho|lay|can) )?(?:(?:mot|1) )?(?:goi y|mach nuoc)(?: (?:mot |1 )?nuoc)?', raw
    ) or raw in (
        'minh nen di gi',
        'minh nen di nuoc nao',
        'minh nen bat dau tu dau nhi',
        'goi y di nao',
        'goi y minh mot nuoc',
        'goi y cho minh mot nuoc',
        'cho minh goi y voi',
        'giup minh mot nuoc',
        'co the goi y duoc khong',
        'minh bi roi',
        'minh bi qua',
        'bi qua',
        'di nuoc nao bay gio',
        'nen di con nao',
        'goi y mot nuoc hay',
        'goi y cho minh mot nuoc hay',
        'goi y cho minh nuoc di',
        'nuoc nay nen di gi',
        'minh nen danh gi',
        'di nuoc nao tot',
    ):
        return 'hint', None
    if raw in (
        'do minh',
        'do toi',
        'do co',
        'do nua',
        'ra cau do',
        'cau khac',
        'do cau khac',
        'them cau nua',
        'do tiep',
        'do minh mot cau',
        'cho minh mot cau do',
        'mot cau do',
    ):
        return 'quiz', None
    if raw in (
        'thoi do',
        'thoat cau do',
        'thoat do',
        'dung do',
        'quay lai van co',
        'quay lai choi',
        'choi tiep',
        'thoi khong do nua',
    ):
        return 'leave_quiz', None
    if raw in ('noi dap an', 'dap an la gi', 'dap an', 'xem dap an', 'bo qua', 'minh chiu', 'cho xem dap an'):
        return 'reveal', None
    if raw in ('it noi thoi', 'tat binh luan', 'yen lang mot chut', 'de minh suy nghi'):
        return 'quiet', True
    if raw in ('bat binh luan', 'noi chuyen tiep', 'binh luan tiep'):
        return 'quiet', False
    role = re.fullmatch(
        r'(?:chuyen sang )?(?:dong vai|vai|che do|lam) (huan luyen vien|ban be|doi thu)', raw
    )
    if role:
        return 'role', {'huan luyen vien': 'coach', 'ban be': 'friend', 'doi thu': 'rival'}[role[1]]
    if raw in (
        'day minh choi',
        'lam thay',
        'chi minh choi',
        'vua choi vua chi minh',
        'che do huong dan',
        'huong dan minh choi',
    ):
        return 'role', 'coach'
    if raw in (
        'choi kich tinh',
        'treu nhau chut cho vui',
    ):
        return 'role', 'rival'
    if raw in (
        'noi chuyen binh thuong',
        'noi chuyen binh thuong thoi',
        'choi kieu ban be',
        'choi nhu ban be',
    ):
        return 'role', 'friend'
    sound = sound_request(raw)
    if sound is not None:
        return 'sound', sound
    if raw in (
        'loa dang bat khong',
        'loa dang tat khong',
        'loa dang bat hay tat',
        'loa co bat khong',
        'loa bat chua',
        'loa dang bat a',
        'loa dang tat a',
    ):
        return 'sound_status', None
    table_cmd = surrender_clean_request(raw, plain, '?' in text)
    if table_cmd is not None:
        return table_cmd, None
    pause_cmd = pause_resume_request(raw, plain, '?' in text)
    if pause_cmd is not None:
        return pause_cmd, None
    if reference_request(raw, plain, '?' in text):
        return 'reference', None
    if re.fullmatch(r'(?:co the )?(?:di lai|hoan tac) duoc khong', raw):
        return 'undo', None
    if '?' in text or plain.startswith('tro chuyen '):
        return 'chat', text
    if direct_reference(raw.replace('nhu may goi y', 'nhu ban goi y')) or raw in (
        'chot nuoc do',
        'di theo goi y',
        'choi nuoc vua goi y',
    ):
        return 'reference', None
    if raw in ('thoi', 'thoi bo di', 'bo lenh', 'khoan', 'khoan da', 'huy', 'khoan da dung di nuoc do'):
        return 'cancel', None
    discussion_text = normalize(re.sub(r'\bdùng\b', 'su_dung', text, flags=re.IGNORECASE))
    if DISCUSSION.search(discussion_text):
        return 'chat', text
    if choices:
        selected = choose_source(choices, raw)
        if selected:
            return selected
    if raw in (
        'hoan tac',
        'di lai',
        'lui nuoc',
        'di lai nuoc vua roi',
        'rut lai nuoc vua roi',
        'hoan tac nuoc vua roi',
        'lui mot nuoc',
        'di nham roi',
        'minh di nham',
        'minh di nham roi',
        'xin di lai',
        'cho minh di lai',
        'cho di lai',
        'quay lai nuoc truoc',
    ):
        return 'undo', None
    if raw in ('minh dau hang', 'toi dau hang', 'minh xin thua', 'toi xin thua'):
        return 'surrender', None
    if raw in (
        'choi van moi',
        'lam van nua',
        'choi van nua',
        'choi lai',
        'xep lai ban',
        'xep lai ban co',
        'bat dau van moi',
    ):
        return 'reset', None
    if raw in ACTIONS:
        return ACTIONS[raw], None
    raw = re.sub(
        r'^(?:(?:minh|toi|to|em|hay|cu|di chuyen|di|dua|chuyen|danh|dat|chon|cho|day|nhay|keo|quan|con|nuoc|dung) )+',
        '',
        raw,
    )
    # Keep "lấy Mã B10" as a capture, but strip "lấy" before a full move.
    raw = re.sub(
        r'^lay (?=.+ (?:sang|den|toi|qua|vao|ra|len|xuong|lui|ve|tien|tan|thoai|binh|ngang|an|bat) )',
        '', raw,
    )
    raw = re.sub(r'^(?:con|quan) ', '', raw)
    raw = re.sub(r'^sau (?=(?:xe|ma|phao|tot|chot|tuong|voi|si)\b)', 'hau ', raw)
    has_accents = any(ord(ch) > 127 for ch in text)
    if has_accents and re.search(
        r'\b(?:xe|mã|ma|pháo|phao|tốt|tot|chốt|chot|tượng|tướng|tuong|voi|sĩ|si)\s+sau\b',
        text.casefold(),
    ):
        raw = re.sub(r'\b(xe|ma|phao|tot|chot|tuong|voi|si) sau\b', r'\1 hau', raw, count=1)
    raw = re.sub(r'\bngua\b', 'ma', raw)
    raw = re.sub(r'^tinh(?= ?[1-9] )', 'voi', raw)
    raw = re.sub(r'\b(?:xoi|dop|bat|chem)\b', 'an', raw)
    raw = re.sub(r'^p([1-9]) ?b([1-9])$', r'phao \1 binh \2', raw)
    raw = re.sub(r'^m([1-9]) ?t([1-9])$', r'ma \1 tien \2', raw)
    raw = re.sub(r'\b(binh|tien|thoai) lam$', r'\1 5', raw)
    # Parse traditional Vietnamese notation before coordinate commands.
    words = ' '.join({**NUMBERS, 'tu': '4'}.get(w, w) for w in raw.split())
    tandem = re.fullmatch(
        r'(?:(tien|truoc|hau|sau) (\w+)|(\w+) (tien|truoc|hau|sau))(?: ?([1-9]))? '
        r'(tien|tan|len|binh|ngang|thoai|lui) ?([1-9])',
        words,
    )
    if tandem:
        pos1, piece1, piece2, pos2, file_hint, direction, step = tandem.groups()
        piece_word = piece1 or piece2
        rank_mark = '+' if (pos1 or pos2) in ('tien', 'truoc') else '-'
        suffix = DIRECTION[direction] + step
        kinds = requested_pieces(piece_word, text, spoken=spoken)
        if kinds:
            notation = game.notation()
            matches = []
            for kind in kinds:
                for key in (kind + rank_mark + suffix, rank_mark + (file_hint or '') + suffix):
                    if key in notation and notation[key] not in matches:
                        matches.append(notation[key])
            if len(matches) == 1:
                return 'move', matches[0]
        return 'clarify', None
    match = re.fullmatch(r'(\w+) ?([1-9]) (tien|tan|len|binh|ngang|thoai|lui) ?([1-9])', words)
    if match:
        suffix = match[2] + DIRECTION[match[3]] + match[4]
        kinds = requested_pieces(match[1], text, spoken=spoken)
        if kinds:
            notation = game.notation()
            for kind in kinds:
                if kind + suffix in notation:
                    return 'move', notation[kind + suffix]
            if match[2] == '6' and re.search(r'\bsau\b', raw):
                rear_suffix = '-' + DIRECTION[match[3]] + match[4]
                for kind in kinds:
                    if kind + rear_suffix in notation:
                        return 'move', notation[kind + rear_suffix]
            return 'move', None
        # Live sometimes transcribes spoken “Pháo hai” as “V2”. Only use
        # this voice correction if file/direction uniquely identify a cannon.
        if spoken and match[1] in ('p', 'v') and match[3] == 'binh':
            notation = game.notation()
            candidates = [k for k in notation if k.endswith(suffix)]
            if candidates == ['C' + suffix]:
                return 'move', notation[candidates[0]]
        return 'clarify', None
    # Normalize mixed traditional file number + coordinate/capture phrasing
    # (e.g. "pháo 2 ăn mã h10", "pháo 2 ăn mã", "pháo 8 sang e3", "xe 1 ăn tốt")
    file_prefix = re.match(
        r'^((?:(?:dung|lay) )?)(xe|ma|phao|tot|chot|tuong|voi|si|soai) ?([1-9]) '
        r'(an|bat|lay|diet|xoi|sang|den|toi|qua|vao|ra|len|xuong|lui|ve|tien|thoai|binh)\b(.*)$',
        words,
    )
    if file_prefix:
        lead, p_word, f_digit, verb, rest = file_prefix.groups()
        col = RED_FILES[f_digit]
        allowed_kinds = {
            k.translate(str.maketrans('HE', 'NB'))
            for k in requested_pieces(p_word, text, spoken=spoken)
        }
        on_file = [c for c, p in game.board.items() if c[0] == col and p in allowed_kinds]
        if len(on_file) == 1:
            raw = f'{lead}{p_word} {on_file[0]} {verb}{rest}'
        else:
            return 'clarify', None
    # Normalize the phrase before the spoken digit "tám" consumes "tâm".
    cmd = text_form(raw.replace('trung tam', 'giua'))
    if selected:
        if re.fullmatch(r'an (?:con|quan) (?:do|kia|nay)', cmd):
            return 'target', selected
        short = re.fullmatch(rf'(?:(sang|toi|den|an) )?(?:o )?({CELL})', cmd)
        if short:
            if short[1] == 'an' and not game.board.get(short[2], '').islower():
                return 'target', selected
            return 'move', selected + short[2]
        if re.fullmatch(r'an (?:con |quan )?(?:xe|ma|phao|tot|chot|tuong|voi|si)(?: (?:o )?[A-I]\d+)?', cmd):
            cmd = selected + ' ' + cmd
    advance = re.fullmatch(r'(?:len|tien) ma (?:ben )?(trai|phai)', cmd)
    if advance:
        return choice([
            move for move in game.legal
            for src, dst in [squares(move)]
            if game.board[src] == 'N' and int(dst[1:]) > int(src[1:])
            and (src[0] < 'E' if advance[1] == 'trai' else src[0] > 'E')
        ])
    # Natural Vietnamese capture commands:
    # 1) "pháo b3 ăn mã b10", "dùng pháo b3 ăn con mã ở b10", "b3 ăn mã b10"
    cap_full = re.fullmatch(
        rf'(?:(?:dung|lay) )?(?:(\w+)(?: (?:ben )?(trai|phai))? )?(?:(?:tu|o) )?({CELL}) '
        rf'(?:an|bat|lay|diet|xoi)(?: (?:con|quan))? (\w+)(?: (?:den|cua may|cua ban))?(?: (?:o|tai))? ({CELL})',
        cmd,
    )
    if cap_full:
        src_word, _side, src_cell, dst_word, dst_cell = cap_full.groups()
        if src_word and src_word not in PIECES:
            return 'chat', text
        if dst_word not in PIECES and dst_word not in ('o', 'con', 'quan'):
            return 'chat', text
        if src_word:
            allowed_src = {
                k.translate(str.maketrans('HE', 'NB'))
                for k in requested_pieces(src_word, text, spoken=spoken)
            }
            if game.board.get(src_cell, '').upper() not in allowed_src:
                return 'move', None
        if dst_word in PIECES:
            allowed_dst = {
                k.translate(str.maketrans('HE', 'NB'))
                for k in requested_pieces(dst_word, text, spoken=spoken)
            }
            if game.board.get(dst_cell, '').upper() not in allowed_dst:
                return 'move', None
        return 'move', src_cell + dst_cell
    # 2) Resolve optional attacker and required victim against legal captures.
    attacker = rf'(?:(?:tu|o) )?({CELL})|(\w+)(?: (?:ben )?(trai|phai))?(?: (?:tu|o)? ?({CELL}))?'
    cap_by_victim = re.fullmatch(
        rf'(?:(?:dung|lay) )?(?:(?:{attacker}) )?'
        rf'(?:an|bat|lay|diet|xoi)(?: (?:con|quan))? (\w+)(?: (?:den|cua may|cua ban))?',
        cmd,
    )
    if cap_by_victim:
        src_cell_a, src_word, side, src_cell_b, victim_word = cap_by_victim.groups()
        src_cell = src_cell_a or src_cell_b
        if (not src_word or src_word in PIECES) and victim_word in PIECES:
            src_kinds = (
                {k.translate(str.maketrans('HE', 'NB')) for k in requested_pieces(src_word, text, spoken=spoken)}
                if src_word
                else None
            )
            if src_cell and src_kinds and game.board.get(src_cell) not in src_kinds:
                return 'move', None
            victim_kinds = {
                k.translate(str.maketrans('HE', 'NB'))
                for k in requested_pieces(victim_word, text, spoken=spoken)
            }
            matches = []
            for move in game.legal:
                s, d = squares(move)
                if src_cell and s != src_cell:
                    continue
                if side and not (s[0] < 'E' if side == 'trai' else s[0] > 'E'):
                    continue
                if src_kinds and game.board.get(s, '') not in src_kinds:
                    continue
                target_piece = game.board.get(d, '')
                if target_piece and target_piece.islower() and target_piece.upper() in victim_kinds:
                    matches.append(move)
            if matches:
                return choice(matches)
            # If source cell is specified and a matching enemy piece exists on board,
            # pass a concrete illegal pair so explain_illegal() gives exact rule feedback.
            if src_cell and game.board.get(src_cell, '').isupper():
                enemies = [
                    c for c, p in game.board.items() if p.islower() and p.upper() in victim_kinds
                ]
                same_line = [c for c in enemies if c[0] == src_cell[0] or c[1:] == src_cell[1:]]
                if len(same_line) == 1:
                    return 'move', src_cell + same_line[0]
                if len(enemies) == 1:
                    return 'move', src_cell + enemies[0]
            return 'move', None
    # 3) "ăn mã b10", "bắt tốt ở e7", "ăn con ở b10", "ăn b10", "lấy xe a10"
    cap_target = re.fullmatch(
        rf'(?:an|bat|lay|diet|xoi)(?: (?:con|quan))?(?: (\w+))?(?: (?:den|cua may|cua ban))?(?: (?:o|tai))? ({CELL})',
        cmd,
    )
    if cap_target:
        victim_word, dst_cell = cap_target.groups()
        if victim_word and victim_word not in PIECES and victim_word not in ('o', 'tai'):
            return 'chat', text
        if victim_word in PIECES:
            victim_kinds = {
                k.translate(str.maketrans('HE', 'NB'))
                for k in requested_pieces(victim_word, text, spoken=spoken)
            }
            if game.board.get(dst_cell, '').upper() not in victim_kinds:
                return 'move', None
        matches = [m for m in game.legal if squares(m)[1] == dst_cell]
        if matches:
            return choice(matches)
        return 'move', None
    # 4) Cell + direction + steps: "tốt e4 tiến 1", "xe a1 lên 2", "tướng e2 lùi 1"
    step_move = re.fullmatch(
        rf'(?:(\w+) )?(?:(?:o|tu) )?({CELL}) (tien|tan|len|thoai|lui|xuong) ?([1-9])',
        cmd,
    )
    if step_move:
        src_word, src_cell, direction, count = step_move.groups()
        if not src_word or src_word in PIECES:
            if src_word:
                allowed = {
                    k.translate(str.maketrans('HE', 'NB'))
                    for k in requested_pieces(src_word, text, spoken=spoken)
                }
                if game.board.get(src_cell, '').upper() not in allowed:
                    return 'move', None
            delta = int(count) if direction in ('tien', 'tan', 'len') else -int(count)
            r2 = int(src_cell[1:]) + delta
            if 1 <= r2 <= 10:
                return 'move', f'{src_cell}{src_cell[0]}{r2}'
            return 'move', None
    # Commands with a named piece and a destination, with optional source/side.
    target = re.fullmatch(
        rf'(?:(?:dung|lay) )?(\w+)(?: (?:ben )?(trai|phai)| (?:(?:o|tu) )?({CELL}))? '
        rf'(?:sang|den|toi|qua|vao|ra|len|xuong|lui|ve|tien|thoai|binh|an|bat) '
        rf'(?:(?:o|tai) )?({CELL}|giua)',
        cmd,
    )
    if target and target[1] in PIECES:
        name, side, source, dst = target.groups()
        candidate_kinds = [
            k.translate(str.maketrans('HE', 'NB'))
            for k in requested_pieces(name, text, spoken=spoken)
        ]
        if dst == 'giua' and 'C' not in candidate_kinds:
            return 'clarify', None
        if source and dst != 'giua':
            move = source + dst
            if game.board.get(source) and game.board[source].upper() not in candidate_kinds:
                return 'move', None
            return 'move', move
        by_kind = []
        for kind in candidate_kinds:
            sources = sorted(c for c, p in game.board.items() if p == kind)
            if side:
                sources = [c for c in sources if (c[0] < 'E' if side == 'trai' else c[0] > 'E')]
            moves = []
            for cell in sources:
                if source and cell != source:
                    continue
                move = cell + ('E' + cell[1:] if dst == 'giua' else dst)
                if move in game.legal:
                    moves.append(move)
            if moves:
                by_kind.append(moves)
        if len(by_kind) > 1:
            return 'clarify', None
        return choice(by_kind[0] if by_kind else [])
    if re.fullmatch(r'(?:tot|chot) giua (?:tien|len)(?: 1)?', cmd):
        return choice(
            [
                m
                for m in game.legal
                if m[0] == 'E' and game.board[squares(m)[0]] == 'P' and squares(m)[1][0] == 'E'
            ]
        )
    # A1A2, H3-E3 or "chuyển pháo từ ô H3 sang E3".
    pair = re.fullmatch(
        rf'(?:(\w+) )?(?:tu )?(?:o )?({CELL})'
        rf' *(?:sang|den|toi|qua|vao|an|tien|tan|len|lui|thoai|binh|ngang|→|->|-)? *(?:o )?({CELL})',
        cmd,
    )
    if pair:
        kind, source, destination = pair.groups()
        if kind and kind != 'tu' and kind != 'o':
            if kind not in PIECES:
                return 'chat', text
            allowed = {
                k.translate(str.maketrans('HE', 'NB'))
                for k in requested_pieces(kind, text, spoken=spoken)
            }
            if game.board.get(source, '').upper() not in allowed:
                return 'move', None
        return 'move', source + destination
    packed = raw.replace(' ', '').upper()
    if re.fullmatch(CELL + CELL, packed):
        return 'move', packed
    return 'chat', text


def repeats_playback(speech, playback):
    """Match a replay, not a short answer to a question about two pieces."""

    def words(line):
        tokens = re.findall(r'\w+', normalize(line))
        return ' '.join(NUMBERS.get(w, w) for w in tokens)

    def notation(line):
        # Compare spoken notation before "xe 1" can become a coordinate.
        for piece, file, direction, step in re.findall(
            r'\b(\w+?) ?([1-9]) (tien|tan|len|binh|ngang|thoai|lui) ?([1-9])\b', line
        ):
            if piece in ('v', 'p') and direction == 'binh':
                piece = 'phao'
            if piece in PIECES:
                yield PIECES[piece], file, DIRECTION[direction], step

    spoken, heard = words(playback), words(speech)
    if not heard:
        return False
    if heard == spoken:
        return True
    if '?' in speech or heard.startswith('may oi '):
        return False
    if len(heard.split()) >= 5 and f' {heard} ' in f' {spoken} ':
        return True
    if heard in ('do minh', 'van moi', 'don ban', 'goi y', 'hoan tac', 'dau hang', 'xin thua', 'thu lai'):
        return f' {heard} ' in f' {spoken} '
    if heard in PIECES and spoken.startswith(heard + ' '):
        return True
    if set(notation(heard)).intersection(notation(spoken)):
        return True
    cells = coordinates(speech)
    if len(cells) != 2:
        return False
    # Live can join the last word of one fragment to the next cell.
    previous = coordinates(re.sub(rf'(?<=\w)({CELL})\b', r' \1', playback))
    return any(cells == previous[i : i + 2] for i in range(len(previous) - 1))


def asks_last_move(text):
    """The transport's recall fallback always describes Mây, who plays Black."""
    return bool(re.fullmatch(
        r'(?:may oi )?(?:ban|may|(?:quan )?den) (?:vua|moi|vua moi) (?:di|dat|danh|chuyen)'
        r'(?: quan)?(?: vao| o| sang)? (?:o nao|dau|nuoc nao)(?: vay| the| nhi| day| a)*',
        normalize(text).rstrip('?.!…'),
    ))


class XiangqiLive(LiveSession):
    worker_args = ('--xiangqi',)
    asks_last_move = staticmethod(asks_last_move)

    def __init__(self, solo, audio):
        super().__init__(solo, audio)
        self.last_echo = None
        self.check_against = ''

    def event(self, event, text=''):
        if event == 'activity' or (event == 'input' and not self.input):
            self.solo.touch_activity()
        if event == 'prosody':
            if isinstance(text, dict) and isinstance(text.get('score'), (int, float)):
                arousal = text.get('arousal') if isinstance(text.get('arousal'), (int, float)) else None
                confidence = (
                    float(text['confidence'])
                    if isinstance(text.get('confidence'), (int, float))
                    else 0.75
                )
                self.solo.last_prosody = dict(text)
                if hasattr(self.solo, 'log_debug'):
                    self.solo.log_debug(
                        'PROSODY',
                        f'{text.get("tag", "")} ({text.get("score")}) F0={text.get("f0_hz")}Hz C={text.get("spectral_centroid_hz")}Hz',
                    )
                self.solo.mood.add_prosody(
                    float(text['score']),
                    monotonic(),
                    str(text.get('tag', '')),
                    arousal=float(arousal) if arousal is not None else None,
                    confidence=confidence,
                )
            return
        if event == 'speaker_echo':
            self.last_echo = monotonic(), text
            return
        if event == 'input' and not self.input:
            # Snapshot on the first ASR fragment. A long answer to this very
            # input must never be compared with the player's own question.
            self.check_against = ''
            if self.last_echo and monotonic() - self.last_echo[0] < 1.6:
                self.check_against = self.last_echo[1]
            self.last_echo = None
        if (
            event in ('read_board', 'check_input', 'input_end', 'interrupted', 'end')
            and self.check_against
            and self.input
            and not self.discard
            and not (self.question or self.automatic or self.readback)
            and repeats_playback(self.input, self.check_against)
        ):
            # Suppress both the board preview and the eventual command. Cut
            # the model reply as well to avoid another trip through the mic.
            self.input = self.output = ''
            if event not in ('interrupted', 'end'):
                self.cut()
        super().event(event, text)

    def classify(self, text):
        return self.solo.interpret(text, spoken=True)[:2]

    def stop(self, error=None):
        self.last_echo = None
        self.check_against = ''
        self.solo.dialogue.options = None
        super().stop(error)

    def prompt_for(self, text):
        match = self.solo
        ctx = board_context(match.game)
        facts = [f'Đang ở {ctx["phase"]}. {ctx["balance"]}']
        story = story_summary(match.game)
        if story:
            facts.append('Diễn biến: ' + story)
        facts.append(f'Vai trò: {match.role}')
        if match.dialogue.name:
            facts.append('Tên người chơi là ' + match.dialogue.name)
        if match.selected:
            facts.append('Bạn đang chọn quân ở ' + match.selected)
        if match.quiz:
            facts.append('Đang đố, chỉ gợi mở. ' + match.quiz.question(match.game))
        elif match.ready:
            detail = discussed(match.game, text)
            if detail:
                facts.append('Đang bàn, chưa đi. ' + detail)
            tac = board_tactics(match.game)
            if tac['captures']:
                facts.append('Nước ăn quân HỢP LỆ của Đỏ: ' + '; '.join(tac['captures'][:4]))
            if tac['checks']:
                facts.append('Nước chiếu HỢP LỆ của Đỏ: ' + '; '.join(tac['checks'][:2]))
            if tac['threats']:
                facts.append('Quân Đỏ đang bị dọa: ' + '; '.join(tac['threats'][:2]))
        if match.game.turns:
            last_turn = match.game.turns[-1]
            actor_label = 'Người chơi (Đỏ)' if last_turn.red else 'Mây (Đen)'
            facts.append(f'Nước gần nhất: {actor_label} vừa đi ' + last_turn.label.replace('→', 'sang'))
        if match.game.result:
            winner_text = {
                'red': 'Người chơi (Đỏ) thắng',
                'black': 'Mây (Đen) thắng',
                'draw': 'Hòa',
            }[match.game.result]
            reason_text = f' ({match.game.reason})' if match.game.reason else ''
            facts.append(f'Kết quả ván: {winner_text}{reason_text}')
        if match.hint and not match.quiz:
            facts.append('Nước được đánh dấu là ' + match.hint)
        facts.append(match.status)
        facts.append(match.tone())
        return (
            'Bối cảnh bàn cờ (Mây cầm Đen, Người chơi cầm Đỏ). '
            + '. '.join(f.rstrip('.') for f in facts)
            + '\nNgười chơi nói: '
            + text
        )

    def opponent_won(self):
        return self.solo.game.result == 'black'

    def selected(self, move):
        return move

    def choose(self, moves, timeout):
        if self.wake_on_input:
            self.start()
        future = Future()
        if not self.ready and not self.process:
            future.set_exception(ValueError('Hãy kết nối lại Gemini Live.'))
            return future
        game = self.solo.game
        self.request_id += 1
        data = {
            'variant': 'xiangqi',
            'fen': game.fen,
            'level': self.solo.context['level'],
            'target_elo': self.solo.context['opponent_elo'],
            'mood': self.solo.context['expression_hint'],
            'thinking_seconds': self.solo.context['thinking_seconds'],
            'options': [{'id': i + 1, 'move': m} for i, m in enumerate(moves)],
        }
        self.selection = Selection(self.request_id, moves, data, future, timeout)
        self.poll_selection()
        return future

    def remember(self, question, answer='', *, version=None):
        if self.solo.quiz or not self.solo.game.red:
            return
        asked_cells, suggested_cells = coordinates(question), coordinates(answer)
        q_check = normalize(re.sub(r'\bdùng\b', 'su_dung', question, flags=re.IGNORECASE))
        if re.search(r'\b(?:dung|khong di|huy|khoan|hoac)\b', q_check):
            self.solo.dialogue.reference = None
            return
        game = self.solo.game
        suggestions = _mentioned_moves(game, answer)
        move = None
        pair = _directional_pair(question, asked_cells)
        if pair in game.legal:
            if not suggestions or suggestions == {pair}:
                move = pair
        elif len(asked_cells) <= 1 and len(suggestions) == 1:
            candidate = next(iter(suggestions))
            if not asked_cells or asked_cells[0] in squares(candidate):
                move = candidate
        if move:
            origin = self.origin[0] if self.origin else self.solo.command_version()
            self.solo.dialogue.reference = (version or origin, monotonic(), move)
        elif asked_cells or suggested_cells:
            # Ambiguous coordinates were discussed — clear any stale hint reference.
            self.solo.dialogue.reference = None

    def last_move_reply(self):
        return recall(self.solo.game, False)

    def board(self):
        match = self.solo
        game = match.game
        data = game.snapshot()
        data.pop('id')
        data['recent'] = [
            {**item, 'who': 'Người chơi (Đỏ)' if item['side'] == 'red' else 'Mây (Đen)'}
            for item in data['recent']
        ]
        if game.result:
            data['winner'] = {
                'red': 'Người chơi (Đỏ) thắng',
                'black': 'Mây (Đen) thắng',
                'draw': 'Hòa',
            }[game.result]
        ctx = board_context(game)
        data['phase'] = ctx['phase']
        data['balance'] = ctx['balance']
        data['role'] = match.role
        story = story_summary(game)
        if story:
            data['story'] = story
        data['selected'] = match.selected
        data['ready'] = match.ready
        data['status'] = match.status
        data['tone'] = match.tone()
        data['speaker_on'] = self.sound
        data['legal_moves'] = game.legal if match.ready and game.red and not match.quiz else []
        if match.ready and game.red and not match.quiz:
            tac = board_tactics(game)
            if tac['captures']:
                data['captures'] = tac['captures']
            if tac['checks']:
                data['checks'] = tac['checks']
            if tac['threats']:
                data['threats'] = tac['threats']
        if match.dialogue.name:
            data['player_name'] = match.dialogue.name
        if match.quiz:
            data['quiz'] = match.quiz.question(game)
        elif match.ready:
            detail = discussed(game, self.question or self.input)
            if detail:
                data['discussed'] = detail
        if self.exact_line:
            data['say_exactly'] = self.exact_line
        elif self.input and not self.question and not self.readback and not self.automatic:
            _, _, line = match.interpret(self.input, spoken=True)
            if line:
                data['say_exactly'] = line
        return data
