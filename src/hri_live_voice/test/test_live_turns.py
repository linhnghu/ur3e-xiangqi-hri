"""Live turn boundaries using the SDK types and a local pipe, without a network."""

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from hri_live_voice.live_session import LiveSession


@pytest.mark.parametrize("ending", ["interrupted", "end"])
def test_replacement_waits_for_old_turn(ending):
    solo = Mock()
    live = LiveSession(solo, False)
    live.ready = True
    live.asks_last_move = Mock(return_value=False)
    live.remember = Mock()
    live.send = Mock()
    live.ask("one")
    live.event("output", "unfinished")
    live.ask("two")
    assert [c.args[0] for c in live.send.call_args_list] == ["text", "cut"]
    live.event("output", "obsolete")
    live.event(ending)
    assert live.question == "two" and live.send.call_args.args == (
        "text",
        live.prompt_for("two"),
    )
    live.event("output", "second reply")
    live.event("end")
    solo.dialogue.lines.append.assert_called_with(("Mây", "second reply"))
    assert live.origin is None


@pytest.fixture
def controller(monkeypatch):
    pytest.importorskip("google.genai")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import live_controller

    monkeypatch.setattr(live_controller, "emit", Mock())
    return live_controller.LiveController(False, xiangqi=True)


def test_readback_stops_on_extra_words(controller):
    controller.echo = "Từ H3 sang E3 nhé!"
    controller.transcript = "Ừ, từ hát ba sang E ba nhé!"
    assert controller.echo_chunk(b"ok") == b"ok"
    controller.transcript += " Chúc mừng bạn đã thắng!"
    assert controller.echo_chunk(b"extra") == b""


def test_reconnect_preserves_buffered_command(controller, monkeypatch):
    async def scenario():
        read, write = os.pipe()
        with (
            os.fdopen(read, "rb", buffering=0) as source,
            os.fdopen(write, "wb", buffering=0) as dest,
        ):
            monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=source))
            session = AsyncMock()
            received = asyncio.Event()
            session.send_realtime_input.side_effect = lambda **_: received.set()
            task = asyncio.create_task(controller.commands(session, Mock(), "test"))
            try:
                dest.write(b'{"kind":"text","value":"first"}\n{"kind":"text",')
                await asyncio.wait_for(received.wait(), timeout=2)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                assert not source.closed
                received.clear()
                task = asyncio.create_task(
                    controller.commands(session, Mock(), "test", resume=True)
                )
                dest.write(b'"value":"second"}\n')
                await asyncio.wait_for(received.wait(), timeout=2)
                assert [
                    c.kwargs["text"]
                    for c in session.send_realtime_input.await_args_list
                ] == ["first", "second"]
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                controller.close_commands()

    asyncio.run(scenario())


def test_worker_preserves_new_text_when_muted_turn_finishes(controller, monkeypatch):
    import gemini_live_worker as worker

    emitted = []
    monkeypatch.setattr(worker, "emit", lambda *args: emitted.append(args))

    async def messages():
        for text in (None, "second reply"):
            yield SimpleNamespace(
                tool_call=None,
                server_content=SimpleNamespace(
                    interrupted=False,
                    input_transcription=None,
                    model_turn=None,
                    output_transcription=SimpleNamespace(text=text) if text else None,
                    turn_complete=True,
                ),
            )
        yield SimpleNamespace(go_away=True)

    controller.muted_turn = True
    controller.active = True
    asyncio.run(
        worker.receive(SimpleNamespace(receive=messages), False, controller, state={})
    )
    assert emitted == [("end",), ("output", "second reply"), ("end",)]
    assert not controller.muted_turn and not controller.active


@pytest.mark.parametrize("kind", ["announce", "react"])
def test_cut_then_automatic_line(kind):
    solo = Mock()
    live = LiveSession(solo, True)
    live.ready = True
    live.send = Mock()
    live.begin()
    live.cut()
    if kind == "announce":
        live.announce("second")
    else:
        live.react("fact", "second")
    assert live.send.call_count == 1
    live.event("interrupted")
    assert live.origin and live.automatic
    live.event("end", live.turn_id - 1)
    assert live.origin
    live.event("end", live.turn_id)
    assert not live.origin


@pytest.mark.parametrize("transcript", ["second", None])
def test_muted_interrupted_followed_by_reply(controller, monkeypatch, transcript):
    import gemini_live_worker as worker

    events = []
    monkeypatch.setattr(worker, "emit", lambda *args: events.append(args))

    async def messages():
        for cut in [True, False]:
            yield SimpleNamespace(
                tool_call=None,
                server_content=SimpleNamespace(
                    interrupted=cut,
                    input_transcription=None,
                    model_turn=None,
                    output_transcription=None
                    if cut or not transcript
                    else SimpleNamespace(text=transcript),
                    turn_complete=not cut,
                ),
            )
        yield SimpleNamespace(go_away=True)

    controller.active = controller.muted_turn = True
    asyncio.run(
        worker.receive(SimpleNamespace(receive=messages), False, controller, state={})
    )
    if transcript:
        assert ("output", "second") in events
    assert events[-1] == ("end",)


def test_board_timeout_is_local(controller, monkeypatch):
    async def timeout(future, timeout):
        raise asyncio.TimeoutError()

    monkeypatch.setattr(asyncio, "wait_for", timeout)
    for kind in ["read_board", "check_input"]:
        result = asyncio.run(controller.inspect_turn(kind))
        assert "error" in result and controller.board_reply is None


def test_bad_json_packets_and_blank_input():
    live = LiveSession(Mock(), True)
    live.process = Mock()
    live.ready = True
    live.buffer = b""
    live.process.stdout.read.return_value = (
        b'null\n[]\nnot-json\n{"event":"input","text":"   "}\n'
    )
    live.tick()
    live.event("input_end")
    assert live.ready and not live.readback


def test_speech_check_timeout_discards_unverified_output(controller, monkeypatch):
    import gemini_live_worker as worker

    events = []
    monkeypatch.setattr(worker, "emit", lambda *args: events.append(args))
    controller.inspect_turn = AsyncMock(return_value={"error": "timeout"})

    async def messages():
        yield SimpleNamespace(
            tool_call=None,
            server_content=SimpleNamespace(
                interrupted=False,
                input_transcription=SimpleNamespace(text="H3 sang E3"),
                model_turn=None,
                output_transcription=SimpleNamespace(text="chưa xác nhận"),
                turn_complete=True,
            ),
        )
        yield SimpleNamespace(go_away=True)

    asyncio.run(
        worker.receive(SimpleNamespace(receive=messages), False, controller, state={})
    )
    assert events == [("input", "H3 sang E3"), ("interrupted",)]
    assert not controller.active
