"""Conservative Vietnamese command grammar and time-weighted expression hints."""
from collections import Counter, deque
import re
import unicodedata


class ExpressionWindow:
    def __init__(self):
        self.samples = deque(maxlen=60)

    def add(self, label, now):
        # Cap at 2 Hz so a burst of camera messages cannot change difficulty.
        if self.samples and now - self.samples[-1][0] > 2:
            self.samples.clear()
        if not self.samples or now - self.samples[-1][0] >= 0.5:
            self.samples.append((now, label))

    @staticmethod
    def trend(samples, now, slow):
        valid = [(t, label) for t, label in samples if label in ('vui', 'buon', 'binh_thuong')]
        if (len(valid) < 10 or len(valid) < 0.6 * len(samples) or now - valid[-1][0] > 2
                or valid[-1][0] - valid[0][0] < 5):
            return 'khong_ro'
        counts = Counter(label for _, label in valid)
        for label in ('vui', 'buon', 'binh_thuong'):
            # Thinking time can corroborate repeated sad labels, never replace them.
            last_five = sum(v == label for _, v in valid[-5:])
            threshold = 55 if slow and label == 'buon' and last_five >= 4 else 60
            if counts[label] * 100 >= threshold * len(valid) and last_five >= 3:
                return label
        return 'khong_ro'

    def summary(self, now, think_seconds, override='auto'):
        recent = [(t, label) for t, label in self.samples if 0 <= now - t <= 25]
        valid = [(t, label) for t, label in recent if label in ('vui', 'buon', 'binh_thuong')]
        counts = Counter(label for _, label in valid)
        # Don't let neutral frames from an earlier turn mask a sustained change.
        focus = [sample for sample in recent if now - sample[0] <= 7]
        hint = self.trend(focus, now, think_seconds >= 22)
        if hint == 'khong_ro':
            hint = self.trend(recent, now, think_seconds >= 22)
        level = {'vui': 'hard', 'buon': 'easy'}.get(hint, 'normal')
        return {'level': level if override == 'auto' else override, 'auto_level': level,
                'level_source': 'manual' if override != 'auto' else 'camera' if hint != 'khong_ro' else 'default',
                'expression_hint': hint,
                'samples': len(valid), 'smiles': counts['vui'], 'sad_labels': counts['buon'],
                'thinking_seconds': int(max(0, think_seconds))}


NUMBERS = dict(zip('mot hai ba bon nam sau bay tam chin'.split(), '123456789'))
LEVELS = {'auto': 'Tự động', 'easy': 'Nhẹ nhàng', 'normal': 'Cân bằng', 'hard': 'Hết sức'}
ACTIONS = {'huy': 'cancel', 'huy lenh': 'cancel',
           'don ban': 'clean', 'don ban co': 'clean', 'dau hang': 'surrender',
           'van moi': 'reset', 'choi de': 'easy', 'choi kho': 'hard',
           'choi het suc': 'hard', 'nhe tay': 'easy', 'tu dong': 'auto',
           'choi binh thuong': 'normal', 'thu lai': 'retry', 'goi y': 'hint'}


def parse_command(text):
    text = text.strip().rstrip('.,!?…').strip()
    plain = normalize(text)
    if plain.startswith(('tro chuyen ', 'robot oi ', 'ro bot oi ')):
        skip = 3 if plain.startswith('ro bot oi ') else 2
        return 'chat', text.replace(',', ' ', 1).split(maxsplit=skip)[-1]
    if plain in ACTIONS:
        return ACTIONS[plain], None
    plain = re.sub(r'^(?:toi|minh)(?: muon)? ', '', plain)
    words = ' '.join(NUMBERS.get(w, w) for w in plain.split())
    # Whisper can split the letter from the digit or spell it phonetically.
    rows = {'a': 'A', 'b': 'B', 'be': 'B', 'bo': 'B', 'c': 'C', 'xe': 'C', 'co': 'C'}
    words = re.sub(r'\b(a|b|be|bo|c|xe|co) ?([123])\b',
                   lambda m: rows[m[1]] + m[2], words)
    cell = r'([ABC][123]|[1-9])'
    place = r'(?:dat|danh|di)(?: quan)?(?: vao| o| tai)?(?: o)?(?: so)? '
    move = r'(?:chuyen|di chuyen|doi)(?: quan)?(?: tu| o)?(?: o)?(?: so)? '
    direction = r' (?:sang|den|qua)(?: o)?(?: so)? '

    def number(token):
        from .game import cell_number
        return cell_number(int(token) if token.isdigit() else token)

    if re.fullmatch(r'[ABC][123]', words):
        return 'move', (None, number(words))
    match = re.fullmatch(place + cell, words)
    if match:
        return 'move', (None, number(match[1]))
    match = re.fullmatch(move + cell + direction + cell, words)
    if not match:
        match = re.fullmatch(r'([ABC][123]) *(?:->|→|sang) *([ABC][123])', words)
    if match:
        return 'move', (number(match[1]), number(match[2]))
    return 'unknown', None


def normalize(text):
    plain = unicodedata.normalize('NFD', text.casefold().replace('đ', 'd'))
    plain = ' '.join(''.join(c for c in plain if not unicodedata.combining(c)).replace(',', ' ').split())
    # Speech transcription can concatenate "ô B2" as "OB2".
    return re.sub(r'\bo([abc] ?[123])\b', r'o \1', plain)


def named_cells(plain):
    """Resolve only unambiguous positions on the labelled A1–C3 grid."""
    def corner(match):
        row = 'a' if match[1] == 'tren' else 'c'
        return row + ('1' if match[2] == 'trai' else '3')
    plain = re.sub(r'\bgoc (tren|duoi) (?:ben )?(trai|phai)\b', corner, plain)
    plain = re.sub(r'\bgoc (trai|phai) (?:o )?(tren|duoi)\b',
                   lambda m: ('a' if m[2] == 'tren' else 'c') + ('1' if m[1] == 'trai' else '3'), plain)
    return re.sub(r'\b(?:o giua|o trung tam|trung tam)\b(?! (?:ben |hang |cot |tren|duoi|trai|phai))',
                  'b2', plain)


def mentions(text):
    """Only explicit board coordinates, in order. Never guess a D slot."""
    words = ' '.join(NUMBERS.get(w, w) for w in named_cells(normalize(text)).split())
    rows = {'a': 'A', 'b': 'B', 'be': 'B', 'c': 'C', 'xe': 'C'}
    return tuple(dict.fromkeys(rows[row] + col for row, col in
                               re.findall(r'\b(a|b|be|c|xe) ?([123])\b', words)))


DISCUSSION = re.compile(
    r'\b(?:nghi sao|nghi gi|the nao|tai sao|vi sao|lieu|nen|neu|gia su|thu hoi|'
    r'co the|co nen|hay khong|khong|ko|dung|thi sao|co tot|co on|co loi|duoc khong|'
    r'khoan|chua|hay la|hoac|phan tich|nhan xet|danh gia|goi y|giai thich|'
    r'vi du|toi vua|minh vua|da dat|da di|da danh|duoc chu|on chu|nhi|a nhi)\b')
MOTION = re.compile(r'\b(?:danh|di|dat|chuyen|choi|dich|vao|chon|chot|ha quan|lay quan)\b')
REFERENCE = re.compile(r'\b(?:o do|o day|o ay|vao do|cho do|nuoc do|nhu vay|nhu ban goi y)\b')


def direct_reference(text):
    return bool(re.fullmatch(
        r'(?:(?:u|ok|duoc|roi) )?(?:(?:vay|the)(?: thi)? )?(?:hay |cu )?(?:danh|dat|di|choi|chon)(?: quan)? '
        r'(?:vao do|(?:vao )?o (?:do|day|ay)|nuoc do|nhu ban goi y)(?: (?:luon|di|nhe|nha))*',
        normalize(text).rstrip('.,!…')))


def asks_last_move(text):
    return bool(re.fullmatch(
        r'(?:may oi )?(?:ban|may|quan do) (?:vua|moi|vua moi) (?:di|dat|danh|chuyen)'
        r'(?: quan)?(?: vao| o| sang)? (?:o nao|dau|nuoc nao)(?: vay| the| nhi| day| a)*',
        normalize(text).rstrip('?.!…')))


def level_request(plain, question=False):
    """Match a whole request, not a discussion about changing difficulty."""
    plain = re.sub(r'^(?:may oi |may |ban |robot oi |hay |lam on |(?:toi|minh) muon )+', '', plain)
    polite = re.fullmatch(r'(?:co the )?(.+) duoc khong|co the (.+) khong', plain)
    if polite:
        plain = polite[1] or polite[2]
    elif question:
        return None
    plain = re.sub(r'(?: (?:nhe|nha|di|voi|thoi|nua|ma))+$', '', plain)
    if (re.fullmatch(r'(?:dung|khong can) nhuong(?: (?:cho )?(?:toi|minh|to|em))?', plain)
            or plain in ('choi het suc', 'danh het suc', 'choi that', 'choi kho')):
        return 'hard'
    if plain in ('tu dong', 'choi tu dong', 'theo cam xuc', 'choi theo cam xuc'):
        return 'auto'
    if plain in ('choi binh thuong', 'choi can bang'):
        return 'normal'
    if re.fullmatch(r'(?:(?:choi|danh) )?(?:nhe tay|nhe nhang|de hon|nhuong(?: tay)?)'
                    r'(?: (?:(?:cho|voi) )?(?:toi|minh|to|em))?(?: (?:(?:mot|1) )?(?:ti|ty|chut|xiu|hon))?', plain):
        return 'easy'


def reported_mood(text):
    """Only explicit first-person reports, never a question or quoted example."""
    match = re.fullmatch(r'(?:toi|minh|to|em) (?:dang )?(?:cam thay |thay )?(?:hoi |rat )?'
                         r'(buon|vui)(?: qua| lam| roi)?', normalize(text).rstrip('!.…'))
    return match[1] if match else None


def classify(text, auto_chat=True):
    """Only unambiguous commands take the fast path. Advice never creates an action."""
    text = text.strip()
    if not text:
        return 'ignore', None
    plain = normalize(text).rstrip('.,!?…')
    if plain.startswith('tro chuyen '):
        return 'chat', text.split(maxsplit=2)[-1]
    addressed = re.match(r'^(?:ro\s*bot\s+ơi|robot oi|mây(?: ơi)?|may oi)[,\s]+', text, re.I)
    if addressed:
        text = text[addressed.end():].strip()
        plain = normalize(text).rstrip('.,!?…')
    if plain == 'goi y' and '?' not in text:
        return 'hint', None
    level = level_request(plain, '?' in text)
    if level:
        return level, None
    if '?' in text or DISCUSSION.search(plain):
        return ('chat', text) if auto_chat or addressed else ('unknown', None)
    action, args = parse_command(text)
    if action != 'unknown':
        return action, args
    # Keep polite requests on the same path as short commands.
    cleaned = re.sub(r'^(?:hay |lam on |ban |nho ban |cho (?:toi|minh) )+', '', named_cells(plain))
    cleaned = re.sub(r'^(?:(?:toi|minh|to) )?(?:chon|chot) ', 'dat ', cleaned)
    cleaned = re.sub(r'\b(?:giup|cho|ho) (?:toi|minh)\b', '', cleaned)
    cleaned = re.sub(r'(?: (?:nhe|nha|di|voi))+$', '', cleaned.strip())
    cleaned = ' '.join(cleaned.split())
    polite = parse_command(cleaned)
    if MOTION.search(plain) and polite[0] == 'move':
        return polite
    if not auto_chat and not addressed:
        return 'unknown', None
    if MOTION.search(plain) and (mentions(text) or REFERENCE.search(plain)):
        return 'interpret', text
    if re.match(r'^(?:dat|danh|di chuyen|chuyen)(?: quan)?(?: vao)?(?: o)? [a-d]\s*\d+\s*$', plain):
        return 'clarify', None
    return 'chat', text
