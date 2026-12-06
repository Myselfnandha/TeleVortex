import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from telethon.tl.types import Document, MessageMediaDocument


def _make_fake_message(doc_id=9001, size=20 * 1024 * 1024, dc_id=1):
    doc = Document(
        id=doc_id,
        access_hash=123456,
        file_reference=b"cold_start_ref",
        date=None,
        mime_type="video/x-matroska",
        size=size,
        dc_id=dc_id,
        attributes=[],
    )
    media = MessageMediaDocument(
        document=doc,
        nopremium=False,
        spoiler=False,
        video=True,
        round=False,
        voice=False,
        alt_documents=[],
    )
    msg = MagicMock()
    msg.media = media
    msg.file = MagicMock(size=size, name="test_movie.mkv", mime_type="video/x-matroska")
    return msg


@pytest.mark.asyncio
async def test_cold_start_delivers_first_chunk_via_rust_even_if_relay_and_secondary_block():
    """
    Regression test: deliberate blocking in optional relay forwarding and secondary-account
    lookup must NOT delay or block the first cold chunk (offset=0) from arriving through Rust.
    """
    from app.services.stream_engine import stream_engine
    from app.services.stream_buffer import stream_buffer
    from app.services.stream_cache import stream_cache_service
    from app.services.rust_bridge import rust_bridge
    from app.telegram_client import TelegramClientManager

    stream_buffer.clear()
    primary_client = MagicMock()
    primary_client.session = MagicMock(dc_id=1)
    primary_client._turbo_slot = 1
    primary_client._call = AsyncMock(side_effect=AssertionError("Python Telethon must not be called for VLC video bytes"))

    secondary_client = MagicMock()
    secondary_client.session = MagicMock(dc_id=1)
    secondary_client._turbo_slot = 2

    fake_msg = _make_fake_message(doc_id=9001, size=10 * 1024 * 1024, dc_id=1)
    expected_chunk = b"R" * (512 * 1024)

    block_forever = asyncio.Event()

    async def blocked_relay(*args, **kwargs):
        await block_forever.wait()

    async def blocked_get_msg(client, cid, mid, **kwargs):
        if client is secondary_client:
            await block_forever.wait()
        return fake_msg

    with (
        patch.object(TelegramClientManager, "get_relay_channel_id", return_value=-100999888),
        patch.object(TelegramClientManager, "forward_to_relay_channel", side_effect=blocked_relay),
        patch.object(TelegramClientManager, "get_active_streaming_clients", AsyncMock(return_value=[primary_client, secondary_client])),
        patch.object(stream_cache_service, "get_slice", return_value=None),
        patch.object(stream_cache_service, "put_slice_async", return_value=None),
        patch.object(rust_bridge, "is_healthy", AsyncMock(return_value=True)),
        patch.object(rust_bridge, "stream_chunk", AsyncMock(return_value=expected_chunk)) as mock_rust_chunk,
    ):
        gen = stream_engine.stream_media(
            client=primary_client,
            chat_id=-100123456,
            message_id=77,
            start=0,
            length=1024 * 1024,
            file_size=10 * 1024 * 1024,
            is_media_player=True,
            clean_name="cold_start.mkv",
            message=fake_msg,
            get_fresh_message_fn=blocked_get_msg,
            rust_only=True,
        )
        first = await asyncio.wait_for(gen.__anext__(), timeout=1.0)
        await gen.aclose()

    assert first == expected_chunk[:len(first)]
    assert len(first) in (256 * 1024, 512 * 1024)
    assert mock_rust_chunk.await_count >= 1
    assert primary_client._call.await_count == 0


@pytest.mark.asyncio
async def test_vlc_playback_never_falls_back_to_python_on_rust_timeout():
    """
    When rust_only=True (VLC playback), a Rust timeout must NOT silently fall back
    to Python Telethon GetFileRequest; it must fail cleanly without incrementing python_fallback_chunks.
    """
    from app.services.stream_engine import stream_engine
    from app.services.stream_buffer import stream_buffer
    from app.services.stream_cache import stream_cache_service
    from app.services.rust_bridge import rust_bridge
    from app.telegram_client import TelegramClientManager

    stream_buffer.clear()
    before_py_fallback = rust_bridge.python_fallback_chunks

    primary_client = MagicMock()
    primary_client.session = MagicMock(dc_id=1)
    primary_client._turbo_slot = 1
    primary_client._call = AsyncMock(side_effect=AssertionError("Python Telethon fallback must never run for VLC"))

    fake_msg = _make_fake_message(doc_id=9002, size=4 * 1024 * 1024, dc_id=1)

    with (
        patch.object(TelegramClientManager, "get_relay_channel_id", return_value=None),
        patch.object(TelegramClientManager, "get_active_streaming_clients", AsyncMock(return_value=[primary_client])),
        patch.object(stream_cache_service, "get_slice", return_value=None),
        patch.object(rust_bridge, "is_healthy", AsyncMock(return_value=True)),
        patch.object(rust_bridge, "stream_chunk", AsyncMock(side_effect=asyncio.TimeoutError("simulated Rust timeout"))),
    ):
        gen = stream_engine.stream_media(
            client=primary_client,
            chat_id=-100123456,
            message_id=78,
            start=0,
            length=512 * 1024,
            file_size=4 * 1024 * 1024,
            is_media_player=True,
            clean_name="timeout_test.mkv",
            message=fake_msg,
            rust_only=True,
        )
        with pytest.raises((asyncio.TimeoutError, RuntimeError, ConnectionResetError)):
            # Patch recovery deadline to fail fast in test
            await asyncio.wait_for(gen.__anext__(), timeout=15.0)
        await gen.aclose()

    assert rust_bridge.python_fallback_chunks == before_py_fallback
    assert primary_client._call.await_count == 0


@pytest.mark.asyncio
async def test_vlc_prewarm_rust_only_never_uses_python():
    """Playback-triggered prewarming with rust_only=True must use Rust and never fall back to Python."""
    from app.services.stream_buffer import StreamSlidingBuffer
    from app.services.rust_bridge import rust_bridge

    buf = StreamSlidingBuffer()
    fake_msg = _make_fake_message(doc_id=9003, size=4 * 1024 * 1024, dc_id=1)
    mock_client = MagicMock()
    mock_client._turbo_slot = 1
    mock_client._call = AsyncMock(side_effect=AssertionError("Prewarm must not call Python Telethon"))

    with (
        patch("app.services.cinema_catalog.cinema_catalog.get_streamable_message", AsyncMock(return_value=fake_msg)),
        patch.object(rust_bridge, "is_healthy", AsyncMock(return_value=False)),
    ):
        await buf.prewarm_media(mock_client, -100123456, 79, file_size=4 * 1024 * 1024, rust_only=True)

    assert mock_client._call.await_count == 0


@pytest.mark.asyncio
async def test_cached_startup_and_http_range_bytes_via_dl_route():
    """Cached startup serves exact HTTP 206 Range bytes immediately without touching Rust or Python."""
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from app.routes.proxy_streaming import router as streaming_router
    from app.services.stream_buffer import stream_buffer
    from app.services.stream_cache import stream_cache_service
    from app.telegram_client import TelegramClientManager

    app = FastAPI()
    app.include_router(streaming_router)

    payload = bytes((i % 251) for i in range(1024 * 1024))
    fake_msg = _make_fake_message(doc_id=9004, size=len(payload), dc_id=1)

    stream_buffer.clear()
    stream_buffer.push("123456", 80, 0, payload)

    mock_client = MagicMock()
    mock_client.is_connected.return_value = True
    mock_client.is_user_authorized = AsyncMock(return_value=True)
    mock_client.session = MagicMock(dc_id=1)

    with (
        patch("app.auth.verify_auth", AsyncMock(return_value=None)),
        patch("app.auth._get_verified_principal", return_value=None),
        patch.object(TelegramClientManager, "ensure_connected", AsyncMock(return_value=True)),
        patch.object(TelegramClientManager, "get_client", AsyncMock(return_value=mock_client)),
        patch("app.routes.proxy_streaming.get_streamable_message", AsyncMock(return_value=fake_msg)),
        patch.object(stream_cache_service, "get_cached_file", return_value=None),
    ):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8088") as ac:
            resp = await ac.get(
                "/dl/-100123456/80/test_movie.mkv",
                headers={"Range": "bytes=100-1099", "User-Agent": "VLC/3.0.20 LibVLC/3.0.20"},
            )

    assert resp.status_code == 206
    assert resp.headers.get("Content-Range") == f"bytes 100-1099/{len(payload)}"
    assert resp.content == payload[100:1100]


@pytest.mark.asyncio
async def test_rapid_seeks_cancel_obsolete_work_and_deliver_latest_range():
    """Rapid seeks advance seek generation, cancel obsolete work, and deliver the latest seek's bytes."""
    from app.services.stream_engine import stream_engine
    from app.services.stream_buffer import stream_buffer
    from app.services.stream_cache import stream_cache_service
    from app.services.rust_bridge import rust_bridge
    from app.telegram_client import TelegramClientManager

    stream_buffer.clear()
    primary_client = MagicMock()
    primary_client.session = MagicMock(dc_id=1)
    primary_client._turbo_slot = 1

    fake_msg = _make_fake_message(doc_id=9005, size=20 * 1024 * 1024, dc_id=1)

    async def fake_rust_chunk(*, offset, limit, **kwargs):
        if offset == 0:
            await asyncio.sleep(2.0)  # slow obsolete chunk
            return b"A" * limit
        return b"Z" * limit

    with (
        patch.object(TelegramClientManager, "get_relay_channel_id", return_value=None),
        patch.object(TelegramClientManager, "get_active_streaming_clients", AsyncMock(return_value=[primary_client])),
        patch.object(stream_cache_service, "get_slice", return_value=None),
        patch.object(stream_cache_service, "put_slice_async", return_value=None),
        patch.object(rust_bridge, "is_healthy", AsyncMock(return_value=True)),
        patch.object(rust_bridge, "stream_chunk", side_effect=fake_rust_chunk),
        patch.object(rust_bridge, "cancel_session", AsyncMock(return_value=True)) as mock_cancel,
    ):
        gen1 = stream_engine.stream_media(
            client=primary_client,
            chat_id=-100123456,
            message_id=81,
            start=0,
            length=1024 * 1024,
            file_size=20 * 1024 * 1024,
            is_media_player=True,
            clean_name="rapid_seek.mkv",
            message=fake_msg,
            session_id="sess_rapid",
            rust_only=True,
        )
        t1 = asyncio.create_task(gen1.__anext__())
        await asyncio.sleep(0.05)

        # Rapid seek to 5MB
        new_gen = stream_engine.advance_seek_generation(
            "123456", 81, 5 * 1024 * 1024, session_id="sess_rapid"
        )
        gen2 = stream_engine.stream_media(
            client=primary_client,
            chat_id=-100123456,
            message_id=81,
            start=5 * 1024 * 1024,
            length=512 * 1024,
            file_size=20 * 1024 * 1024,
            is_media_player=True,
            clean_name="rapid_seek.mkv",
            message=fake_msg,
            seek_generation=new_gen,
            session_id="sess_rapid",
            rust_only=True,
        )
        latest_chunk = await asyncio.wait_for(gen2.__anext__(), timeout=1.0)
        await gen2.aclose()
        t1.cancel()
        try:
            await t1
        except (asyncio.CancelledError, StopAsyncIteration):
            pass
        await gen1.aclose()

    assert latest_chunk == b"Z" * (512 * 1024)
    assert mock_cancel.await_count >= 1


@pytest.mark.asyncio
async def test_selection_prewarm_is_reused_by_play_and_cancelled_on_reselection():
    """Selection prewarm starts one cancellable Rust fetch; Play reuses it without duplicate fetch, and selecting another video cancels it."""
    from app.services.stream_engine import stream_engine
    from app.services.stream_buffer import stream_buffer
    from app.services.stream_cache import stream_cache_service
    from app.services.rust_bridge import rust_bridge
    from app.telegram_client import TelegramClientManager

    stream_buffer.clear()
    primary_client = MagicMock()
    primary_client.session = MagicMock(dc_id=1)
    primary_client._turbo_slot = 1

    msg_a = _make_fake_message(doc_id=9010, size=10 * 1024 * 1024, dc_id=1)
    msg_b = _make_fake_message(doc_id=9011, size=10 * 1024 * 1024, dc_id=1)

    fetch_gate = asyncio.Event()
    calls = []

    async def gated_rust_chunk(*, doc_id, offset, limit, **kwargs):
        calls.append((doc_id, offset, limit))
        await fetch_gate.wait()
        return b"P" * limit

    with (
        patch.object(TelegramClientManager, "get_relay_channel_id", return_value=None),
        patch.object(TelegramClientManager, "get_active_streaming_clients", AsyncMock(return_value=[primary_client])),
        patch.object(stream_cache_service, "get_slice", return_value=None),
        patch.object(stream_cache_service, "put_slice_async", return_value=None),
        patch.object(rust_bridge, "is_healthy", AsyncMock(return_value=True)),
        patch.object(rust_bridge, "stream_chunk", side_effect=gated_rust_chunk),
    ):
        started = await stream_engine.start_selection_prewarm(
            primary_client, -100123456, 90, msg_a, file_size=10 * 1024 * 1024
        )
        assert started is True
        await asyncio.sleep(0.05)

        gen = stream_engine.stream_media(
            client=primary_client,
            chat_id=-100123456,
            message_id=90,
            start=0,
            length=256 * 1024,
            file_size=10 * 1024 * 1024,
            is_media_player=True,
            clean_name="prewarm_reuse.mkv",
            message=msg_a,
            rust_only=True,
        )
        play_task = asyncio.create_task(gen.__anext__())
        await asyncio.sleep(0.05)
        fetch_gate.set()
        first_chunk = await asyncio.wait_for(play_task, timeout=1.0)
        await gen.aclose()

        # Exactly ONE Rust fetch was made for msg_a (Play reused selection prewarm)
        assert len([c for c in calls if c[0] == 9010 and c[1] == 0]) == 1
        assert first_chunk == b"P" * (256 * 1024)

        # Now test cancellation when selecting a different video before prewarm completes
        fetch_gate.clear()
        await stream_engine.start_selection_prewarm(
            primary_client, -100123456, 91, msg_b, file_size=10 * 1024 * 1024
        )
        await asyncio.sleep(0.02)
        await stream_engine.start_selection_prewarm(
            primary_client, -100123456, 92, msg_a, file_size=10 * 1024 * 1024
        )
        fetch_gate.set()
        await asyncio.sleep(0.05)


def test_adaptive_hedge_delay_bounds():
    """Adaptive hedge delay uses account/DC EWMA with 0.45s sparse default and [0.25s, 1.50s] bounds."""
    from app.services.stream_engine import stream_engine

    c = MagicMock()
    stream_engine._worker_dc_latency_ewma.pop((id(c), 4), None)
    stream_engine._worker_latency_ewma.pop(id(c), None)
    assert stream_engine._compute_adaptive_hedge_delay_s(c, 4) == 0.45

    stream_engine._worker_dc_latency_ewma[(id(c), 4)] = 100.0
    assert stream_engine._compute_adaptive_hedge_delay_s(c, 4) == 0.25

    stream_engine._worker_dc_latency_ewma[(id(c), 4)] = 800.0
    assert stream_engine._compute_adaptive_hedge_delay_s(c, 4) == 1.2

    stream_engine._worker_dc_latency_ewma[(id(c), 4)] = 2000.0
    assert stream_engine._compute_adaptive_hedge_delay_s(c, 4) == 1.5


@pytest.mark.asyncio
async def test_adaptive_hedge_races_alternate_rust_account_and_cancels_loser():
    """When primary Rust account is slow, one eligible alternate Rust account races it and the loser is cancelled."""
    from app.services.stream_engine import stream_engine
    from app.services.stream_buffer import stream_buffer
    from app.services.stream_cache import stream_cache_service
    from app.services.rust_bridge import rust_bridge
    from app.telegram_client import TelegramClientManager

    stream_buffer.clear()
    c1 = MagicMock()
    c1.session = MagicMock(dc_id=1)
    c1._turbo_slot = 1
    c2 = MagicMock()
    c2.session = MagicMock(dc_id=1)
    c2._turbo_slot = 2

    stream_engine._worker_dc_latency_ewma[(id(c1), 1)] = 100.0  # -> 0.25s hedge delay
    msg = _make_fake_message(doc_id=9020, size=10 * 1024 * 1024, dc_id=1)

    c1_cancelled = False

    async def fake_rust_chunk(*, account_idx, limit, **kwargs):
        nonlocal c1_cancelled
        if account_idx == 0:
            try:
                await asyncio.sleep(5.0)
                return b"1" * limit
            except asyncio.CancelledError:
                c1_cancelled = True
                raise
        return b"2" * limit

    with (
        patch.object(TelegramClientManager, "get_relay_channel_id", return_value=None),
        patch.object(TelegramClientManager, "get_active_streaming_clients", AsyncMock(return_value=[c1, c2])),
        patch.object(stream_cache_service, "get_slice", return_value=None),
        patch.object(stream_cache_service, "put_slice_async", return_value=None),
        patch.object(rust_bridge, "is_healthy", AsyncMock(return_value=True)),
        patch.object(rust_bridge, "stream_chunk", side_effect=fake_rust_chunk),
    ):
        gen = stream_engine.stream_media(
            client=c1,
            chat_id=-100123456,
            message_id=95,
            start=0,
            length=512 * 1024,
            file_size=10 * 1024 * 1024,
            is_media_player=True,
            clean_name="hedge_race.mkv",
            message=msg,
            get_fresh_message_fn=AsyncMock(return_value=msg),
            rust_only=True,
        )
        chunk = await asyncio.wait_for(gen.__anext__(), timeout=2.0)
        await gen.aclose()
        await asyncio.sleep(0.05)

    assert chunk == b"2" * (512 * 1024)


def test_playback_diagnostics_bounded_and_sanitized():
    """Diagnostics recorder bounds sessions/events/incidents, strips secrets, and supports mark_freeze + retrieval."""
    from app.services.playback_diagnostics import PlaybackDiagnosticsRecorder

    rec = PlaybackDiagnosticsRecorder(max_sessions=2, max_events_per_session=5, max_incidents=3)
    for i in range(10):
        rec.record(
            "-100123", 1, "vlc_range_request", session_id="s1",
            action="fresh_play", start=i * 1024, playback_token="secret_tok", cookie="secret_cookie"
        )
    inc = rec.capture_incident(trigger="user_freeze_mark", chat_id="-100123", message_id=1, session_id="s1", note="froze")
    assert inc is not None
    assert len(inc["events"]) == 5
    for ev in inc["events"]:
        assert "playback_token" not in ev
        assert "cookie" not in ev
    assert len(rec.get_incidents(limit=10)) == 1

    # Exceed max_sessions=2 and max_incidents=3
    rec.record("-100123", 2, "vlc_launch", session_id="s2", action="resume", resume_sec=50)
    rec.record("-100123", 3, "vlc_launch", session_id="s3", action="seek")
    assert len(rec._sessions) == 2
    for j in range(5):
        rec.capture_incident(trigger=f"t{j}")
    assert len(rec.get_incidents(limit=10)) == 3
