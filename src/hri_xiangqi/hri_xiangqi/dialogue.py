"""Interpret one turn without changing the board or sending a robot command.

The Live board tool previews the same response as the final transcript. Only
Match.hear applies it, after the transport has checked turn freshness.
"""

import re
from time import monotonic

from hri_ur3e_sim.layout import NAMES
from hri_live_voice.player import DISCUSSION, normalize

from .coach import Puzzle, explain_illegal, reason, recall, recap
from .game import CELL, squares
from .speech import ask_source, classify, requested_pieces, text_form

ACK = {
    'easy': 'Ừ, mình nương tay hơn chút cho thoải mái nhé.',
    'hard': 'Được thôi, ván này mình chơi hết sức luôn!',
    'normal': 'Ok, mình chơi cân bằng nhé.',
    'auto': 'Ừ, mình sẽ cứ theo nhịp chơi của bạn nhé.',
    'clarify': 'Bạn nói rõ thêm quân nào hoặc đọc cả hai ô giúp mình nhé.',
    'retry': 'Để mình thử lại xem sao nhé.',
    'undo': 'Ừ, mình trả bàn về lượt trước nhé.',
    'surrender': 'Ừ, bạn đầu hàng nên mình nhận ván thắng này nhé. Lúc nào muốn làm ván mới cứ bảo mình!',
    'surrender_reset': 'Ừ, bạn đầu hàng nên mình nhận ván thắng này và xếp lại bàn mới ngay nhé!',
    'reset': 'Ok, mình xếp lại bàn mới ngay nhé.',
    'clean': 'Ok, mình xếp lại bàn mới ngay nhé.',
    'hint': 'Để mình ngó qua bàn cờ tìm một nước nhé.',
    'pause': 'Ừ, bạn cứ làm việc đi nhé, mình đợi ở đây. Lúc nào quay lại cứ đi quân hoặc bảo mình!',
    'resume': 'Chào bạn quay lại nhé! Vẫn đang là lượt bạn đấy.',
}

_NON_NAME_WORDS = frozenset(
    (
        'nguoi',
        'dang',
        'bi',
        'thay',
        'vui',
        'buon',
        'moi',
        'ban',
        'hoc',
        'sinh',
        'dan',
        'tay',
        'phe',
        'quan',
        'do',
        'den',
        'tre',
        'gia',
        'hay',
        'rat',
        'hoi',
        'day',
        'cung',
        'tan',
        'thu',
        'cao',
        'ga',
        'ke',
        'ai',
        'mot',
    )
)
_NAME_STOP_TAILS = frozenset(('nhe', 'nha', 'a', 'day', 'oi', 'ne', 'ma', 'roi', 'do', 'thoi', 'moi', 'hom', 'di'))


def recent(options, version, ttl=45):
    if options and options[0] == version and monotonic() - options[1] < ttl:
        return options[2]


def introduction(text):
    cleaned = text.strip()
    match = re.fullmatch(
        r'(?:(?:chào|xin chào|hello|hi)(?: mây| bạn)?(?: nhé| nha)?[,!…\s]+|mây ơi[,!…\s]+)?'
        r'(?P<cue>mình tên là|tôi tên là|mình tên|tôi tên|mình là|tôi là|đổi tên mình thành|(?:cứ )?gọi mình là)\s+'
        r'(?P<name>[^\W\d_]{2,16}(?:\s+[^\W\d_]{2,16}){0,3})'
        r'(?:\s*,[^.!…]{0,40}|\s+(?:mình\s+)?mới\s+(?:tập\s+)?chơi)?'
        r'(?:\s+(?:nhé|nha|ạ|đấy|ơi|nè))?[.!…]*',
        cleaned,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    parts = match.group('name').split()
    while parts and normalize(parts[-1]) in _NAME_STOP_TAILS:
        parts.pop()
    if not parts:
        return None
    cue = normalize(match.group('cue'))
    if cue in ('minh la', 'toi la'):
        if normalize(parts[0]) in _NON_NAME_WORDS or not all(w.istitle() for w in parts):
            return None
        if normalize(' '.join(parts)) in {
            'ky su', 'bac si', 'lap trinh vien', 'giao vien', 'con gai', 'con trai', 'fan co tuong', 'khach',
        }:
            return None
    if len(parts) > 1 and any(normalize(w) in ('dang', 'bi', 'thay', 'vui', 'buon', 'nguoi') for w in parts):
        return None
    return ' '.join(w.capitalize() for w in parts)


def offline_small_talk(text, name=''):
    """Warm, concise fallback replies for everyday phrases when running --offline."""
    plain = re.sub(r'^(?:may oi[,!…\s]*|ban oi[,!…\s]*)', '', normalize(text).rstrip('?.!…')).strip()
    call = f' {name}' if name else ''
    if re.fullmatch(r'(?:chao|xin chao|hello|hi)(?: (?:may|ban))?', plain):
        return f'Chào{call}! Hôm nay bạn muốn thử khai cuộc gì nào?'
    if re.fullmatch(r'(?:cam on|thanks|thank you)(?: (?:may|ban))?(?: (?:nhe|nha|nhieu))?', plain):
        return 'Không có gì đâu, chơi vui là chính mà!'
    if re.search(r'\b(?:hay qua|gioi qua|dinh qua|nuoc hay|di hay|thang roi|dep qua)\b', plain):
        return 'Cảm ơn bạn nha, ván này đánh cũng cuốn phết!'
    if re.search(r'\b(?:kho qua|met qua|dau dau|bi qua|roi qua|chong mat)\b', plain):
        return 'Cứ thong thả suy nghĩ nhé, cần gợi ý lúc nào cứ bảo mình.'
    if re.fullmatch(r'(?:tam biet|bye|bai bai|nghi nhe|minh di day)(?: (?:may|ban))?', plain):
        return f'Hẹn gặp lại{call} ở ván sau nhé!'
    return ''


def local_reply(match, plain):
    game, name = match.game, match.dialogue.name
    if plain in (
        'huong dan',
        'giup minh voi',
        'ban lam duoc gi',
        'choi the nao',
        'may lam duoc gi',
        'minh co the noi gi',
    ):
        if match.quiz:
            return 'Đọc ô bạn đoán, hoặc nói “Gợi ý”, “Đáp án” hay “Thôi đố”.'
        if game.result:
            return 'Nói “Tổng kết ván” để xem lại, hoặc “Ván mới” để mình xếp lại bàn.'
        return 'Bạn có thể đọc hai ô, như “H3 sang E3”, hỏi “Gợi ý”, “Đố mình”, hoặc nói “Hoàn tác” để đi lại.'
    if plain in ('minh ten gi', 'ban co nho ten minh khong', 'nho ten minh khong', 'ten minh la gi'):
        return f'Bạn là {name} mà!' if name else 'Mình nên gọi bạn là gì nhỉ?'
    if plain in (
        'tong ket',
        'tong ket van',
        'tong ket van co',
        'tom tat van dau',
        'van nay sao roi',
        'the co sao roi',
    ):
        return recap(game)
    if plain == 'ai thang':
        return {'red': 'Bạn thắng ván này.', 'black': 'Mây thắng ván này.',
                'draw': 'Ván này hòa.'}.get(game.result, 'Ván này chưa kết thúc.')
    if plain in ('tai sao khong di duoc', 'vi sao khong di duoc', 'sao khong di duoc'):
        last = recent(match.dialogue.rejected, match.command_version(), ttl=120)
        return last or 'Bạn muốn hỏi nước đi nào?'
    if plain in ('ty so bao nhieu', 'ti so', 'ty so', 'ti so bao nhieu', 'ai dang dan', 'ty so the nao'):
        s = match.score
        return f'Bạn thắng {s["red"]} ván, mình thắng {s["black"]} ván, hòa {s["draw"]} ván.'
    if plain in (
        'den luot ai',
        'luot ai',
        'den ai roi',
        'ban dang lam gi',
        'robot dang lam gi',
        'may dang lam gi',
    ):
        if match.pending and match.pending[0] == 'turn':
            return 'Tay máy đang đi ' + match.pending[1].label.replace('→', 'sang') + '.'
        if match.ready:
            return 'Đến bạn rồi.' if game.red else 'Đến mình rồi.'
        return match.status + '.'
    last = re.fullmatch(
        r'(?:(?:vua roi|luc nay|ban nay) )?(?:quan )?(minh|toi|to|ban|may|do|den) '
        r'(?:(?:vua|moi|vua moi|da) )?(di|dat|danh|chuyen|an|bat)'
        r'(?: quan)?(?: vao| o| sang)? (?:gi|o nao|dau|nuoc nao|quan nao)(?: vay| the| nhi| day| a)*',
        plain,
    )
    if last and any(word in plain.split() for word in ['vua', 'moi', 'da', 'luc', 'nay']):
        return recall(game, last[1] in ('minh', 'toi', 'to', 'do'), last[2] in ('an', 'bat'))
    move = match.reference()
    if move and plain in (
        'vi sao',
        'tai sao',
        'sao vay',
        'sao lai di vay',
        'vi sao di vay',
        'tai sao di vay',
        'vi sao lai di nuoc do',
        'giai thich them',
    ):
        return reason(game, move)


def puzzle_response(match, text, action, value):
    game, puzzle = match.game, match.quiz
    if action in ('clean', 'reset', 'surrender_reset'):
        return None
    raw = re.sub(r'^may oi[.!…]* *| may oi$', '', text_form(text))
    if raw in ('chiu', 'bo tay'):
        action = 'reveal'
    if action in ('leave_quiz', 'cancel', 'resume'):
        return 'leave_quiz', None, 'Quay lại ván cờ nhé. Vẫn là lượt bạn.'
    if action == 'hint':
        return 'reply', None, puzzle.clue(game)
    if action == 'reveal':
        return 'reveal', puzzle.source + puzzle.answers[0], puzzle.answer(game)
    guess = re.fullmatch(
        rf'(?:(?:minh doan|la|chon|quan o|o|an|sang|den|tai) )*({CELL})(?: nhe| nha| a| day| dung khong| phai khong)?',
        raw,
    )
    if guess:
        cell = guess[1]
    elif action == 'move' and value and squares(value)[0] == puzzle.source:
        cell = squares(value)[1]
    elif action == 'which':
        destinations = {squares(m)[1] for m in value if squares(m)[0] == puzzle.source}
        if len(destinations) != 1:
            return 'reply', None, puzzle.question(game)
        cell = destinations.pop()
    elif action in ('move', 'reference', 'undo', 'surrender'):
        return 'reply', None, 'Mình đang đố thôi. Nói “Thôi đố” để chơi tiếp nhé.'
    else:
        return
    if cell in puzzle.answers:
        return 'solved', puzzle.source + cell, puzzle.answer(game, cell)
    return 'reply', None, puzzle.answer(game, cell)


def interpret(match, text, *, spoken=False):
    game = match.game
    choices = match.offered_moves()
    action, value = classify(text, game, spoken=spoken, choices=choices, selected=match.selected)
    if action == 'target':
        return 'reply', None, f'Bạn muốn quân {value} ăn quân ở ô nào?'
    invitation = recent(match.dialogue.invitation, match.command_version())
    if invitation and action == 'chat':
        answer = normalize(text).rstrip('.!…')
        if answer in (
            'u duoc',
            'ok nhe',
            'u',
            'um',
            'co',
            'ok',
            'duoc',
            'duoc day',
            'dc day',
            'duoc do',
            'u goi y di',
            'goi y di',
            'goi y cho minh di',
            'nho ban nhe',
            'co chu',
            'vang',
        ):
            action = invitation
        elif re.fullmatch(r'(?:thoi )?khong can(?: dau)?(?: nhe| nha)?', answer) or answer in (
            'k can dau',
            'ko can dau',
            'khong',
            'thoi khoi',
            'de minh tu nghi',
            'thoi de minh nghi',
            'chua can dau',
            'khoi can',
            'khong can dau',
            'dung giuc',
            'de minh nghi',
        ):
            return 'decline_nudge', None, 'Ừ, bạn cứ từ từ suy nghĩ nhé, mình không giục đâu.'
    if match.quiz:
        response = puzzle_response(match, text, action, value)
        if response:
            return response
    if action == 'chat':
        name = introduction(text)
        if name:
            return 'name', name, f'Chào {name}! Mình là Mây. Bạn muốn thử một nước hay để mình đố trước?'
        plain = re.sub('^may oi ', '', normalize(text).rstrip('?.!…'))
        line = local_reply(match, plain)
        if line:
            return 'reply', None, line
        if (
            choices
            and ('trai' in plain or 'phai' in plain)
            and ('?' in text or DISCUSSION.search(plain))
        ):
            return 'repeat', None, ask_source(game, choices)
        return 'chat', text, ''
    if action == 'cancel':
        return (
            action,
            None,
            'Tay máy sẽ hoàn tất lệnh đang chạy.' if match.pending else 'Ừ, mình bỏ yêu cầu vừa rồi.',
        )
    if action == 'quiet':
        return action, value, 'Ừ, mình để bạn tập trung.' if value else 'Mình lại bình luận nhé!'
    if action == 'role':
        role_ack = {
            'coach': 'Được rồi, mình vừa chơi vừa chỉ thêm từng nước cho bạn nhé!',
            'rival': 'Ok, ván này lên tinh thần đối thủ dí dỏm một chút nhé!',
            'friend': 'Ừ, mình lại trò chuyện thoải mái như hai người bạn nhé.',
        }
        return action, value, role_ack.get(value, '')
    if action in ('sound', 'sound_status'):
        if not match.live.audio:
            return (
                'sound_status',
                None,
                'Phiên này chỉ dùng chữ. Hãy mở trò chơi với mic để nghe mình nói.',
            )
        if action == 'sound_status':
            if not match.live.ready:
                return action, None, 'Gemini Live chưa kết nối.'
            return (
                action,
                None,
                'Loa đang bật.' if match.live.sound else 'Loa đang tắt. Mình vẫn nghe bạn.',
            )
        if not match.live.ready:
            return action, value, 'Mình sẽ ' + ('bật' if value else 'tắt') + ' loa khi kết nối Live.'
        return action, value, 'Mình bật loa rồi.' if value else 'Mình tắt loa rồi, vẫn nghe bạn nhé.'
    if action == 'leave_quiz':
        if not match.paused:
            return 'reply', None, 'Mình đang ở ván cờ rồi. ' + match.status + '.'
        action = 'resume'
    if action == 'reveal':
        return 'reply', None, 'Nói “Đố mình” để thử một câu trên bàn hiện tại nhé.'
    if action in ('hint', 'quiz', 'which', 'move', 'reference') and (not match.ready or not game.red):
        return (
            'reply',
            None,
            'Ván này kết thúc rồi.' if game.result else 'Chờ bàn cờ sẵn sàng và đến lượt bạn nhé.',
        )
    if action == 'quiz':
        puzzle = Puzzle.create(game, match.quiz_index)
        if not puzzle:
            return 'reply', None, 'Không còn nước đi để đố.'
        return action, puzzle, puzzle.question(game)
    if action == 'which':
        return action, value, ask_source(game, value)
    if action == 'reference':
        value = match.reference()
        if not value:
            return 'reply', None, 'Bạn muốn đi từ ô nào tới ô nào nhỉ?'
        action = 'move'
    if action == 'move':
        if value not in game.legal:
            named = re.search(rf'\b(\w+) (?:o |tu )?({CELL})\b', text_form(text))
            if named and not value:
                piece = game.board.get(named[2])
                kinds = requested_pieces(named[1], text, spoken=spoken)
                if piece and kinds and piece.upper() not in [k.translate(str.maketrans('HE', 'NB')) for k in kinds]:
                    return 'reply', None, f'Quân ở {named[2]} đang là {NAMES[piece.upper()]}. Bạn chọn lại nhé.'
            return 'reply', value, explain_illegal(game, value)
        a, b = squares(value)
        return action, value, f'Từ {a} sang {b} nhé!'
    if action in ('undo', 'retry'):
        if action == 'retry' and match.can_recover:
            return action, None, 'Để mình kiểm tra lại tay máy và vị trí các quân nhé.'
        if action == 'undo' and game.result:
            return 'reply', None, 'Ván đã kết thúc nên không thể hoàn tác. Bạn có thể bắt đầu ván mới.'
        if match.busy and not match.arm:
            return 'reply', None, 'Chờ Mây tính xong nước này nhé.'
        if match.busy or not match.synced:
            return 'reply', None, 'Mình chờ tay máy xong đã nhé.'
        if action == 'undo' and not game.turns:
            return 'reply', None, 'Chưa có lượt để hoàn tác.'
        if action == 'retry' and (game.red or game.result):
            if not game.result and not match.offline and not match.live.process:
                return 'retry', None, 'Mình kết nối lại Live nhé.'
            return 'reply', None, 'Lúc này chưa dùng lệnh đó được.'
    if action in ('surrender', 'clean', 'reset', 'surrender_reset'):
        if match.pending or not match.synced:
            return 'reply', None, 'Mình chờ tay máy xong đã nhé.'
        if action == 'surrender' and game.result:
            return 'reply', None, 'Ván này đã kết thúc rồi. Nói “Dọn bàn” hoặc “Ván mới” để chơi tiếp nhé!'
        if (
            action in ('clean', 'reset')
            and not match.quiz
            and not game.result
            and not game.turns
            and match.positions == match.game.positions
        ):
            return 'reply', None, 'Bàn cờ đã ở thế khai cuộc rồi, bạn cầm Đỏ đi trước nhé!'
    if action == 'pause':
        if game.result:
            return 'reply', None, 'Ván này đã kết thúc rồi, lúc nào rảnh muốn chơi ván mới cứ bảo mình nhé!'
        return action, None, ACK['pause']
    if action == 'resume':
        if game.result:
            return 'reply', None, 'Ván này đã kết thúc rồi. Nói “Ván mới” để bắt đầu lại nhé!'
        if not game.red or match.pending:
            return ('resume' if match.paused else 'reply'), None, 'Chờ mình hoàn tất nước này nhé.'
        if match.paused:
            return action, None, ACK['resume']
        return 'reply', None, 'Vẫn đang là lượt bạn đấy, bạn cứ thong thả đi quân nhé!'
    return action, value, ACK.get(action, '')
