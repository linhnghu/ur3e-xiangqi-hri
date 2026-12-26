"""Gemini side of the private controller pipe. No ROS or robot interface."""
import asyncio
import json
import os
import re
import sys
import unicodedata

from google.genai import types


INSTRUCTION = """Bạn là Mây, bạn chơi cờ AI. Xưng mình, gọi người chơi là bạn, nói tiếng Việt.
Người chơi cầm vàng B, bạn cầm đỏ A. Các hàng A1 A2 A3 / B1 B2 B3 / C1 C2 C3. Tối đa bốn quân mỗi bên.
Đặt hoặc chuyển quân của mình một ô kể cả chéo. Ba quân thẳng hàng thì thắng.
Với câu về bàn cờ, nước đi, gợi ý hoặc "đánh vào đó", gọi read_board một lần
TRƯỚC KHI NÓI. Đợi kết quả rồi mới đáp. Khi nói chuyện đời thường thì trả lời trực tiếp.
Ô null là trống, from=null là đặt quân. Chỉ gợi ý nước thuộc legal_moves cho B.
Trò chuyện như hai người ngồi đối diện cùng chơi, luôn ở vai người cầm quân đỏ.
Đáp đúng ý trong một câu ngắn, thường dưới 15 từ. Chỉ giải thích dài khi được hỏi kỹ.
Nếu bị ngắt lời hãy nghe ý mới, đừng nhắc lại câu cũ. Viết tọa độ dạng A1, B2, C3.
Nhớ cách người chơi muốn được gọi và điều họ vừa kể. Thi thoảng trêu vui nếu hợp cảnh.
Tận dụng lượt trước, tỉ số và chi tiết thế cờ vừa thay đổi, đừng đọc lại cả bàn.
Ưu tiên nhắc đúng ô được hỏi, không tự thêm ô khác. Hạn chế câu cửa miệng, không khen mọi nước.
Dựa vào tone để lựa cách nói, không tự nói về camera, nét mặt, độ khó hay việc nhường.
Nếu người chơi bảo nhường, nhẹ tay, chơi hết sức hoặc tự động, gọi read_board
và đọc say_exactly. Khi họ chia sẻ cảm xúc, lắng nghe và đáp lại ngắn gọn.
Nếu đang nói chuyện khác, tiếp tục chủ đề đó. Không kết thúc mọi câu bằng câu hỏi.
Khi hỏi ý kiến, chỉ tư vấn. Ví dụ "Đặt A1 có tốt không?" → "A1 ở góc, mở được ba đường thắng đấy."
Nghe “Vậy đánh vào đó đi”, “Đặt vào ô đó” hoặc “Đi như bạn gợi ý” là lệnh.
Dù đã biết ô nào, LUÔN gọi read_board lại ngay lúc đó. Nếu có say_exactly,
chỉ nói nguyên câu đó. Phần đi quân diễn ra tự động. Đừng nói về phần mềm.
Nếu hỏi "Bạn vừa đi ô nào vậy?", luôn gọi read_board trước và đọc say_exactly.
Nước đỏ có thể đã đi xong từ lúc bạn nói câu trước. Tuyệt đối không đoán theo trí nhớ.
Với “Sự kiện đã chốt”, dữ liệu trong thông báo đã đủ. Không gọi công cụ.
Phản ứng đúng một câu ngắn như bạn cùng chơi, không thuật lại thông báo.
Tránh các cụm sáo rỗng như “cân bằng thế trận”, “để đáp lại bạn”.
Không tự gán tâm trạng cho người chơi."""


def emit(event, text=''):
    print(json.dumps({'event': event, 'text': text}, ensure_ascii=False), flush=True)


MOVE_CONFIG = types.LiveConnectConfig(
    response_modalities=['AUDIO'],
    system_instruction=(
        'You play red A against yellow B on a 3 by 3 board. Rows A B C, columns 1 2 3. '
        'Three in a line wins. Each side can place up to 4 pieces or move to an '
        'adjacent empty cell including diagonals. From null means place. '
        'Pick exactly one option from the supplied legal list. For hard play to win, '
        'for normal play a balanced game, for easy give yellow a chance. '
        'Call select_red_move immediately, once, with the chosen integer option id. '
        'Do not speak, describe the move, or suggest any other action.'),
    tools=[types.Tool(function_declarations=[types.FunctionDeclaration(
        name='select_red_move', description='Choose a listed option for red.',
        parameters=types.Schema(type='OBJECT', required=['option'],
                                properties={'option': types.Schema(type='INTEGER')}))])],
)


XIANGQI = """Bạn là Mây, người bạn thân ngồi đối diện chơi cờ tướng cùng người chơi. Xưng mình, gọi bạn.
Bạn cầm Đen ở trên, người chơi cầm Đỏ ở dưới, Đỏ đi trước. Cột A đến I từ trái
sang phải, hàng 1 đến 10 từ dưới lên. Ví dụ H3E3 là Pháo 2 bình 5 của Đỏ.
K là Tướng, A Sĩ, B Tượng, N Mã, R Xe, C Pháo, P Tốt. Chữ hoa Đỏ, chữ thường Đen.
QUY TẮC PHÂN BIỆT PHE (BẮT BUỘC):
- side="red" là nước của Người chơi (Bạn). side="black" là nước của Mây (Mình).
- Chỉ khen nước đi của người chơi khi side="red". Tuyệt đối KHÔNG khen người chơi
  về nước đi do Mây (side="black") vừa đi và KHÔNG nhận nhầm nước của Mây là của bạn.
- Khi result="black" hoặc người chơi đầu hàng ("đầu hàng", "xin thua", "chịu thua"),
  Mây (Đen) thắng — tuyệt đối KHÔNG nói người chơi thắng và KHÔNG chúc mừng người chơi thắng.
  Chỉ chúc mừng người chơi thắng khi result="red".
QUY TẮC ĐỌC THẾ CỜ (BẮT BUỘC):
- TUYỆT ĐỐI tin vào dữ liệu đã kiểm chứng từ luật cờ trong read_board/bối cảnh:
  legal_moves, captures, checks, threats và discussed.
- KHÔNG tự đoán ngòi pháo, chân mã hay khẳng định một nước "không hợp lệ" nếu nước đó
  nằm trong legal_moves/captures hoặc được discussed ghi "HỢP LỆ".
- Khi discussed ghi "KHÔNG HỢP LỆ", hãy giải thích đúng theo lý do đã kiểm chứng trong discussed.
Nói tiếng Việt tự nhiên, ấm áp và gần gũi như hai người bạn đang đánh cờ giải trí.
Dùng tiểu từ tiếng Việt (nhé, nha, đấy, à, ừ) vừa phải, không sáo rỗng, không khen lấy lệ
và không kết thúc mọi câu bằng câu hỏi. Khi xác nhận lệnh nhanh thì đáp gọn một câu tự nhiên;
khi người chơi hỏi sâu về nước cờ, thế trận hay đang tâm sự thì đáp 2–3 câu thân tình, nối mạch
câu chuyện và nhớ tên nếu người chơi tự giới thiệu (thỉnh thoảng mới gọi tên cho tự nhiên).
Khi nhắc tới nước cờ, đọc rõ tên quân và hai tọa độ bằng lời (ví dụ "Pháo H3 sang E3" thay vì "H3E3").
Có thể dùng nhẹ thông tin phase (giai đoạn ván), balance (tương quan lực lượng) và story
(mạch diễn biến ván cờ) để nối câu chuyện tự nhiên. Chỉnh giọng theo trường role:
"friend" là bạn thân thoải mái; "coach" là người hướng dẫn ân cần, gợi mở chứ không áp đặt;
"rival" là đối thủ dí dỏm, hào hứng nhưng luôn tôn trọng. Khi gặp trục trặc mạng hoặc tay máy,
xin lỗi ngắn gọn và giữ không khí thoải mái, không đọc lỗi kỹ thuật khô khan.
Nếu người chơi đổi ý, ưu tiên câu mới. Nếu đang có quiz, gợi mở từ từ, không tiết lộ đáp án.
Trường tone chỉ gợi cách nói, luôn ưu tiên lời của người chơi. Không đọc tone,
không tự gán cảm xúc hay nhắc tới camera, độ khó, điểm Elo và điểm cảm xúc.
Với MỌI lượt bằng giọng nói, kể cả khi người chơi vừa ngắt lời, hãy gọi
read_board một lần TRƯỚC KHI NÓI và đợi kết quả. Phải gọi lại cả khi người
chơi chỉ nói "bên phải nhé", "bên trái", "B10", "đố mình", "vì sao", "ừ",
"đánh nước đó", "đi nước đó", "đi theo gợi ý", "chốt nước đó",
"ăn tốt", "ăn mã", "pháo ăn ...", "bắt quân ...",
"đầu hàng", "xin thua", "dọn bàn", "xếp lại bàn", "ván mới", "hoàn tác",
"đợi mình chút", "chờ mình tí", "tạm dừng" hay "quay lại rồi".
Tuyệt đối không tự nhận đã đi quân, đã ăn quân, đã chấp nhận đầu hàng hay đã dọn/xếp lại bàn
nếu chưa gọi read_board và đọc nguyên văn say_exactly. Nếu KHÔNG có say_exactly thì nước cờ
CHƯA HỀ ĐI trên bàn — tuyệt đối không dùng thì quá khứ kiểu "đã ăn gọn" hay "đã đi rồi";
hãy chỉ nhận xét/xác nhận nước hợp lệ và nhắc người chơi có thể nói "đánh nước đó" để thực hiện.
Khi nghe yêu cầu bật, tắt hay hỏi về loa, luôn gọi read_board ngay. Ứng dụng
điều khiển loa của Mây, mic vẫn nghe khi tắt loa. Chỉ đọc câu say_exactly.
speaker_on là trạng thái loa trước yêu cầu. Không tự xác nhận thay đổi.
Với tin nhắn về ván đấu cũng gọi read_board trước khi nói. Trường discussed
là thông tin đã kiểm tra về nước đang bàn, chưa hề đi. Ưu tiên đúng tên quân
và hai tọa độ trong đó. Đừng tự đổi tọa độ sang số lộ, đừng đoán cách gọi nước.
Chỉ nói nguyên văn say_exactly khi có trường này (có thể mở đầu rất nhẹ bằng "Ừ," nếu tự nhiên).
Nếu đang thảo luận thì tư vấn, không tự nhận đã thực hiện lệnh. Khi gợi ý chỉ gợi đúng một nước
Đỏ thuộc legal_moves, nói cả nguồn và đích, kèm lý do ngắn. Dựa vào recent để trả lời
nước đã đi. Khi tay máy bận, phân biệt nước đang thực hiện và nước đã xong.
Nếu chưa rõ lệnh, chỉ hỏi đúng phần còn thiếu. Không tự nhận đã đổi cài đặt.
Chỉ thông báo nước đi đã xác nhận, không phỏng đoán. Nếu người chơi nói chuyện
đời thường thì đáp gọn và tự nhiên, đừng cố kéo về cờ. Riêng với Sự kiện đã chốt hoặc
phản ứng nhanh, không gọi read_board."""

XQ_MOVE = types.LiveConnectConfig(
    response_modalities=['AUDIO'],
    system_instruction=(
        'You play black in Chinese chess (Xiangqi). Red is the human. '
        'Choose exactly one option id from legal black moves already filtered for target_elo. '
        'The first option is closest to the intended strength. Prefer it when in doubt. '
        'Immediately call select_black_move once. Do not speak.'),
    tools=[types.Tool(function_declarations=[types.FunctionDeclaration(
        name='select_black_move', description='Choose a legal move by numeric option id.',
        parameters=types.Schema(type='OBJECT', required=['option'],
                                properties={'option': types.Schema(type='INTEGER')}))])])


async def select_move(api, model, position):
    # A short-lived Live session never sees microphone data or chat. Its
    # only result is a function argument, never the spoken transcription.
    options = position.get('options') or []
    if len(options) == 1 and type(options[0].get('id')) is int:
        return options[0]['id']
    xiangqi = position.get('variant') == 'xiangqi'
    tool = 'select_black_move' if xiangqi else 'select_red_move'
    async with api.live.connect(model=model, config=XQ_MOVE if xiangqi else MOVE_CONFIG) as session:
        await session.send_realtime_input(text=json.dumps(position, ensure_ascii=False))
        async for message in session.receive():
            if message.tool_call:
                calls = message.tool_call.function_calls or []
                if len(calls) != 1 or calls[0].name != tool:
                    break
                args = calls[0].args or {}
                if set(args) == {'option'} and type(args['option']) is int:
                    return args['option']
                break
    raise ValueError('No valid selection')


async def decide(api, model, request):
    result = {'request': request['request']}
    try:
        result['option'] = await asyncio.wait_for(
            select_move(api, model, request['position']), timeout=request['timeout'])
    except asyncio.TimeoutError:
        result['error'] = 'timeout'
    except ValueError:
        result['error'] = 'invalid'
    except Exception:
        result['error'] = 'unavailable'
    emit('decision', result)


LEAD_FILLERS = frozenset(
    ('u', 'um', 'a', 'o', 'ok', 'vang', 'da', 'roi', 'duoc', 'nay', 'nha', 'nhe', 'may', 'oi')
)


_FILES = {'bê': 'b', 'cê': 'c', 'xê': 'c', 'dê': 'd', 'đê': 'd', 'ép': 'f', 'giê': 'g', 'hát': 'h'}
_RANKS = {'một': '1', 'hai': '2', 'ba': '3', 'bốn': '4', 'tư': '4', 'năm': '5',
          'sáu': '6', 'bảy': '7', 'tám': '8', 'chín': '9', 'mười': '10'}
_SPOKEN_CELL = re.compile(rf'\b([a-i]|{"|".join(_FILES)})\s*(10|[1-9]|{"|".join(_RANKS)})\b')


def _strip_lead_fillers(text):
    # Compare spoken coordinates with written cells before dropping fillers like A.
    def cell(match):
        file, rank = match.groups()
        return _FILES.get(file, file) + _RANKS.get(rank, rank)

    text = _SPOKEN_CELL.sub(cell, text.casefold())
    tokens = re.findall(r'\w+', text)
    i = 0
    while i < len(tokens):
        plain = ''.join(
            ch for ch in unicodedata.normalize('NFD', tokens[i].replace('đ', 'd'))
            if not unicodedata.combining(ch)
        )
        if plain in LEAD_FILLERS:
            i += 1
        else:
            break
    return ''.join(tokens[i:])


class LiveController:
    config = types.LiveConnectConfig(
        response_modalities=['AUDIO'],
        input_audio_transcription={},
        output_audio_transcription={},
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(
                    voice_name=os.environ.get('HRI_GEMINI_VOICE', 'Aoede')
                )
            ),
            language_code='vi-VN',
        ),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                prefix_padding_ms=220, silence_duration_ms=650
            )
        ),
        context_window_compression=types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow()
        ),
        system_instruction=INSTRUCTION,
        tools=[types.Tool(function_declarations=[types.FunctionDeclaration(
            name='read_board', description='Xem bàn cờ đã xác nhận, lượt và nước hợp lệ.',
        )])],
    )

    def __init__(self, audio, *, xiangqi=False):
        self.xiangqi = xiangqi
        if xiangqi:
            self.config = self.config.model_copy(update={'system_instruction': XIANGQI})
        self.audio = audio
        self.sound = audio
        self.player = None
        self.playback = None
        self.board_reply = None
        self.inspection = 0
        self.turn_id = self.cut_id = None
        self.reader = None
        self.transport = None
        self.muted_turn = False
        self.active = False
        self.clear_echo()

    def clear_echo(self):
        self.echo = ''
        self.transcript = ''
        self.audible = False
        self.samples = bytearray()
        self.checked = False
        self.has_input = False
        self.announced = False
        self.retry_echo = False
        self.wait_for_tool = False

    def end_playback(self):
        # Only mark a possible echo for text actually played, and only if the
        # mic picked up matching audio. Unspoken suggestions are never marked.
        if (self.xiangqi and self.audible and self.transcript and self.playback
                and self.playback.recent_echo()):
            emit('speaker_echo', self.transcript[-500:])
        self.clear_echo()

    def finish_input(self):
        if self.has_input:
            self.has_input = False
            emit('input_end')

    def echo_chunk(self, data=b''):
        # Stream audio as the command response transcript matches its expected
        # prefix (allowing brief natural Vietnamese leading fillers). Discard
        # the rest if the model veers off script.
        def words(s):
            return re.sub(r'[^\w]', '', s.casefold())
        if self.wait_for_tool:
            return b''
        if not self.transcript:
            if len(self.samples) < 48000:
                self.samples.extend(data)
            return b''
        target = _strip_lead_fillers(self.echo) or words(self.echo)
        cleaned = _strip_lead_fillers(self.transcript)
        if not cleaned:
            if len(self.samples) < 48000:
                self.samples.extend(data)
            return b''
        if not target.startswith(cleaned):
            self.samples.clear()
            return b''
        if not self.announced and cleaned:
            emit('output', self.echo)
            self.announced = True
        if not self.samples:
            return data
        audio = bytes(self.samples) + data
        self.samples.clear()
        return audio

    def silence(self):
        if self.playback is not None:
            self.playback.stopped()
        if self.player and self.player.returncode is None:
            try:
                self.player.kill()
            except ProcessLookupError:
                pass

    def close_commands(self):
        if self.transport is not None:
            self.transport.close()
            self.transport = self.reader = None

    async def commands(self, session, api, model, *, resume=False):
        decision = None
        # A reconnect cancels commands(), but stdin and buffered lines belong
        # to the worker process, not to a single Gemini connection.
        if self.reader is None:
            reader = asyncio.StreamReader()
            self.transport, _ = await asyncio.get_running_loop().connect_read_pipe(
                lambda: asyncio.StreamReaderProtocol(reader),
                os.fdopen(os.dup(sys.stdin.buffer.fileno()), 'rb', buffering=0))
            self.reader = reader
        try:
            if not resume:
                emit('ready')
            while line := await self.reader.readline():
                msg = json.loads(line)
                if msg['kind'] in ('recall', 'react', 'text'):
                    self.turn_id = msg.get('turn')
                if msg['kind'] == 'board':
                    if (msg['value'].pop('_inspection', None) == self.inspection
                            and self.board_reply is not None and not self.board_reply.done()):
                        self.board_reply.set_result(msg['value'])
                elif msg['kind'] == 'choose':
                    if decision and not decision.done():
                        decision.cancel()
                    decision = asyncio.create_task(decide(api, model, msg['value']))
                elif msg['kind'] == 'sound':
                    self.sound = self.audio and msg['value']
                    if not self.sound:
                        self.silence()
                elif msg['kind'] == 'cut':
                    self.cut_id = msg.get('turn')
                    self.muted_turn = self.muted_turn or self.active
                    self.active = False
                    self.silence()
                elif msg['kind'] == 'recall':
                    self.active = True
                    self.clear_echo()
                    self.echo = msg['value']
                    await session.send_realtime_input(
                        text='Sự kiện đã chốt. Chỉ nói đúng câu sau. ' + self.echo)
                elif msg['kind'] == 'react':
                    self.active = True
                    self.clear_echo()
                    payload = msg['value'] if isinstance(msg['value'], dict) else {'fact': str(msg['value'])}
                    fact = payload.get('fact', '')
                    tone = payload.get('tone', '')
                    actor = payload.get('actor', '')
                    if actor == 'may':
                        role_note = (
                            'Nước này do CHÍNH MÂY (quân Đen) vừa đi, KHÔNG phải người chơi. '
                            'Tuyệt đối không khen người chơi hay nói người chơi vừa đi nước này.'
                        )
                    elif actor == 'player':
                        role_note = (
                            'Nước này do NGƯỜI CHƠI (quân Đỏ) vừa đi, KHÔNG phải Mây. '
                            'Nhận xét hướng về nước đi của người chơi (gọi là "bạn").'
                        )
                    else:
                        role_note = (
                            'Lưu ý: Mây cầm quân Đen, Người chơi cầm quân Đỏ; '
                            'không đảo ngược ai đi hoặc ai thắng.'
                        )
                    prompt = (
                        '[HỆ THỐNG BÀN CỜ — KHÔNG PHẢI LỜI NGƯỜI CHƠI] '
                        f'{role_note} '
                        'Phản ứng tự nhiên đúng một câu ngắn bằng tiếng Việt như bạn cùng chơi '
                        '(Mây xưng mình, gọi người chơi là bạn), '
                        'không gọi read_board, không bịa thêm nước đi hay tọa độ khác. '
                        f'Sự kiện đã xác nhận: {fact}'
                    )
                    if tone:
                        prompt += f' Sắc thái: {tone}'
                    await session.send_realtime_input(text=prompt)
                elif msg['kind'] == 'text':
                    self.active = True
                    await session.send_realtime_input(text=msg['value'])
            raise EOFError('Controller closed')
        finally:
            if decision:
                decision.cancel()
                await asyncio.gather(decision, return_exceptions=True)

    async def inspect_turn(self, event):
        self.board_reply = asyncio.get_running_loop().create_future()
        self.inspection += 1
        emit(event, self.inspection)
        try:
            result = await asyncio.wait_for(self.board_reply, timeout=3)
        except asyncio.TimeoutError:
            self.clear_echo()
            self.checked = True
            return {'error': 'Chưa đọc được bàn cờ. Không suy đoán nước đi.'}
        finally:
            self.board_reply = None
        self.echo = result.get('say_exactly', '')
        if self.wait_for_tool:
            self.transcript = ''
            self.samples.clear()
        self.wait_for_tool = bool(self.echo and event == 'check_input')
        self.checked = True
        return result

    async def tool(self, session, call):
        responses = []
        for function in call.function_calls or []:
            result = {'error': 'Chỉ được đọc bàn cờ.'}
            if function.name == 'read_board':
                result = await self.inspect_turn('read_board')
            responses.append(types.FunctionResponse(
                id=function.id, name=function.name, response=result))
        if responses:
            await session.send_tool_response(function_responses=responses)
