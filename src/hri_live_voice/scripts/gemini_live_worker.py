"""Gemini 4 Live transport for standalone checks and the Xiangqi HRI controller."""
import argparse
import asyncio
import os
from pathlib import Path
import sys

from google import genai
from google.genai import types
from live_controller import LiveController, emit

# Ubuntu's system Python provides the GI binding used by the login keyring.
sys.path.append('/usr/lib/python3/dist-packages')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hri_live_voice.gemini_key import GEMINI_HOST, load_gemini_key


MODEL = os.environ.get('HRI_GEMINI_LIVE_MODEL', 'gemini-4-live')
CONFIG = types.LiveConnectConfig(
    response_modalities=['AUDIO'], input_audio_transcription={}, output_audio_transcription={},
    system_instruction=(
        'Hãy nói tiếng Việt, ngắn gọn và tự nhiên. Đây là bản thử đàm thoại về cờ Caro 3×3. '
        'Các ô A1 A2 A3 / B1 B2 B3 / C1 C2 C3. Bạn không được kết nối bàn cờ hay tay máy. '
        'Nếu nghe yêu cầu đánh, hãy nhắc lại tọa độ và nói đây chỉ là bản thử. '
        'Nếu được hỏi ý kiến, chỉ tư vấn, không tuyên bố đã thực hiện nước đi.'
    ),
)


async def audio_process(record, *, use_aec=True):
    # Pair only these two Pulse streams. module-filter-apply owns and removes
    # the WebRTC filter. Fall back cleanly on PipeWire setups lacking the filter.
    args = [
        'parecord' if record else 'pacat', '--raw', '--format=s16le', '--channels=1',
        '--rate=16000' if record else '--rate=24000', '--latency-msec=80',
        '--client-name=May HRI', '--property=application.id=org.ros.hri.may',
    ]
    if use_aec:
        aec_params = 'aec_method=webrtc aec_args="analog_gain_control=0 digital_gain_control=0"'
        args.extend([
            '--property=filter.apply=echo-cancel',
            f'--property=filter.apply.echo-cancel.parameters={aec_params}',
        ])
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.DEVNULL if record else asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE if record else asyncio.subprocess.DEVNULL,
    )
    if use_aec:
        await asyncio.sleep(0.02)
        if proc.returncode is not None:
            return await audio_process(record, use_aec=False)
    return proc


async def stop(proc):
    if proc and proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()


async def send_mic(session, controller=None, playback=None):
    mic = await audio_process(True)
    prosody = None
    if controller:
        from hri_live_voice.playback import ProsodyTracker
        prosody = ProsodyTracker()
    active = 0
    last_activity = 0
    try:
        while True:
            pcm = await mic.stdout.readexactly(1280)
            if playback is not None:
                pcm = playback.filter_mic(pcm)
            if controller:
                if prosody is not None and not (playback is not None and playback.recent_echo()):
                    summary = prosody.feed(pcm)
                    if summary and summary.get('calibrated'):
                        emit('prosody', summary)
                # Defer unsolicited comments while the player is speaking,
                # including the time before the first transcript arrives.
                loud = max(map(abs, memoryview(pcm).cast('h'))) >= 1000
                active = active + 1 if loud else 0
                now = asyncio.get_running_loop().time()
                if active >= 2 and now - last_activity > 0.4:
                    emit('activity')
                    last_activity = now
            await session.send_realtime_input(audio=types.Blob(data=pcm, mime_type='audio/pcm;rate=16000'))
    finally:
        await stop(mic)


async def receive(session, check, controller=None, playback=None, state=None):
    player = None
    total = 0
    label = None
    tool_pending = False

    def close_turn(event):
        # The SDK can finish a cut after the next command is already active.
        old = controller.muted_turn
        turn = controller.cut_id if old else controller.turn_id
        if not (old and controller.active):
            controller.active = False
            controller.end_playback()
            controller.turn_id = None
        controller.muted_turn = False
        controller.cut_id = None
        if turn is None:
            emit(event)
        else:
            emit(event, turn)

    async def play(data):
        nonlocal player
        if not data or check or (controller and (not controller.sound or controller.muted_turn)):
            return
        if player is None or player.returncode is not None:
            player = await audio_process(False)
            if controller:
                controller.player = player
        try:
            # Apply pipe backpressure before queuing another 100 ms.
            for offset in range(0, len(data), 4800):
                if controller and (not controller.sound or controller.muted_turn):
                    break
                block = data[offset:offset + 4800]
                player.stdin.write(block)
                if controller:
                    controller.audible = True
                if playback is not None:
                    playback.played(block)
                await player.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            if not controller or (controller.sound and not controller.muted_turn):
                raise

    try:
        while True:
            async for message in session.receive():
                if state is not None:
                    update = getattr(message, 'session_resumption_update', None)
                    if update and update.resumable and update.new_handle:
                        state['resumption_handle'] = update.new_handle
                    if getattr(message, 'go_away', None) and not check:
                        state['go_away'] = True
                        return
                if controller and message.tool_call:
                    await controller.tool(session, message.tool_call)
                    tool_pending = True
                content = message.server_content
                if not content:
                    continue
                if content.interrupted:
                    if playback is not None:
                        playback.stopped()
                    await stop(player)
                    player = None
                    label = None
                    tool_pending = False
                    if controller:
                        close_turn('interrupted')
                    continue
                if controller and content.input_transcription and content.input_transcription.text:
                    controller.active = True
                    controller.has_input = True
                    emit('input', content.input_transcription.text)
                if controller and controller.muted_turn:
                    # cut closes the old turn. A subsequent text command may
                    # already have reopened active for the following reply.
                    if content.turn_complete:
                        tool_pending = False
                        close_turn('end')
                    continue
                if controller and not controller.active:
                    # A delayed response to a tool can follow an already-complete
                    # answer. Only new user input or an app prompt opens a turn.
                    continue
                if (controller and controller.has_input and not controller.checked
                        and (content.model_turn or content.output_transcription)):
                    # A model can begin answering without calling read_board.
                    # Apply the same speech guard. This never commits a move.
                    result = await controller.inspect_turn('check_input')
                    if 'error' in result:
                        # Never play an unchecked response or commit partial speech.
                        tool_pending = False
                        close_turn('interrupted')
                        continue
                for name, transcript in (('Bạn', content.input_transcription),
                                         ('Gemini', content.output_transcription)):
                    if transcript and transcript.text:
                        if controller:
                            if name == 'Gemini':
                                tool_pending = False
                                controller.transcript += transcript.text
                                if controller.echo:
                                    await play(controller.echo_chunk())
                                    continue
                                emit('output', transcript.text)
                            continue
                        if name != label:
                            print(f'\n{name}  ', end='')
                            label = name
                        print(transcript.text, end='', flush=True)
                if content.model_turn:
                    for part in content.model_turn.parts or []:
                        blob = part.inline_data
                        if not blob or not blob.data or not (blob.mime_type or '').startswith('audio/'):
                            continue
                        total += len(blob.data)
                        if controller and controller.echo:
                            await play(controller.echo_chunk(blob.data))
                        else:
                            await play(blob.data)
                if controller and content.turn_complete:
                    # Gemini can close the tool call turn before speaking its answer.
                    if tool_pending and controller.echo:
                        controller.finish_input()
                    elif (controller.echo and not controller.announced and not controller.muted_turn
                          and not controller.retry_echo):
                        # A premature answer was suppressed. Request only its spoken
                        # replacement, without resubmitting any player command.
                        controller.finish_input()
                        controller.retry_echo = True
                        controller.wait_for_tool = False
                        controller.transcript = ''
                        controller.samples.clear()
                        await session.send_realtime_input(
                            text='Sự kiện đã chốt. Chỉ nói đúng câu sau. ' + controller.echo)
                    elif not tool_pending:
                        if controller.echo and not controller.announced and not controller.muted_turn:
                            emit('output', controller.echo)
                        close_turn('end')
                    tool_pending = False
            if check:
                if not total:
                    raise RuntimeError('Không có dữ liệu tiếng nói trả về.')
                print(f'\nĐã nhận {total} byte âm thanh từ Gemini Live.')
                return
            label = None
    finally:
        await stop(player)


async def run(key, check, controller=None):
    try:
        await _run_sessions(key, check, controller)
    finally:
        if controller:
            controller.close_commands()


async def _run_sessions(key, check, controller):
    client = genai.Client(api_key=key, vertexai=False,
                          http_options={'api_version': 'v1beta', 'base_url': GEMINI_HOST})
    base_config = controller.config if controller else CONFIG
    state = {'resumption_handle': None, 'go_away': False}
    max_reconnects = 5 if controller and not check else 0
    async with client.aio as api:
        for attempt in range(max_reconnects + 1):
            handle = state['resumption_handle']
            state['go_away'] = False
            config = (
                base_config.model_copy(
                    update={'session_resumption': types.SessionResumptionConfig(handle=handle)}
                )
                if controller and not check
                else base_config
            )
            async with api.live.connect(model=MODEL, config=config) as session:
                if check:
                    await session.send_realtime_input(text='Hãy nói một câu ngắn bằng tiếng Việt để chào mình.')
                    await receive(session, True)
                    return
                playback = None
                if not controller or controller.audio:
                    from hri_live_voice.playback import PlaybackGuard
                    playback = PlaybackGuard()
                recv_task = asyncio.create_task(receive(session, False, controller, playback, state))
                tasks = [recv_task]
                if controller:
                    controller.playback = playback
                    tasks.append(asyncio.create_task(
                        controller.commands(session, api, MODEL, resume=attempt > 0)
                    ))
                else:
                    print('Đã kết nối. Mic đang gửi âm thanh tới Google. Nhấn Ctrl+C để thoát.', flush=True)
                if not controller or controller.audio:
                    tasks.append(asyncio.create_task(send_mic(session, controller, playback)))
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    if state['go_away'] and recv_task in done and attempt < max_reconnects:
                        continue
                    for task in done:
                        task.result()
                    return
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)


def main():
    parser = argparse.ArgumentParser(description='Gemini Live')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true', help='Gửi một câu mẫu, không mở mic hay loa')
    mode.add_argument('--controller', action='store_true', help='Kết nối cửa sổ Cờ tướng qua stdin/stdout')
    parser.add_argument('--silent', action='store_true', help='Không mở mic và loa trong cửa sổ Cờ tướng')
    parser.add_argument('--xiangqi', action='store_true')
    args = parser.parse_args()
    controller = None
    if args.controller:
        controller = LiveController(not args.silent, xiangqi=args.xiangqi)

    def error(message):
        if controller:
            emit('error', message)
        else:
            print(message)

    try:
        key = load_gemini_key()
        if not key:
            error('Chưa có khóa. Chạy python3 src/hri_live_voice/hri_live_voice/gemini_key.py')
            return 1
        if not controller:
            print(f'Đang kết nối {MODEL}…', flush=True)
        asyncio.run(asyncio.wait_for(run(key, args.check, controller), timeout=25 if args.check else None))
    except KeyboardInterrupt:
        if not controller:
            print('\nĐã dừng Gemini Live.')
    except Exception as exc:
        detail = str(exc).lower()
        if 'billing' in detail or 'free tier' in detail:
            error('Google yêu cầu bật thanh toán cho dự án của khóa này hoặc chọn dự án đủ điều kiện.')
        elif 'api key' in detail or 'unauthenticated' in detail:
            error('Google từ chối khóa API. Hãy kiểm tra khóa trong AI Studio.')
        elif 'not found' in detail or '404' in detail:
            error('Model chưa khả dụng. Kiểm tra HRI_GEMINI_LIVE_MODEL và quyền truy cập.')
        elif isinstance(exc, asyncio.TimeoutError):
            error('Hết thời gian chờ Gemini Live.')
        else:
            error(f'Gemini Live dừng ({type(exc).__name__}). Kiểm tra kết nối, kho khóa và thiết bị âm thanh.')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
