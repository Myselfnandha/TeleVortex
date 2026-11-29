import asyncio
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import auth as auth_mod
from app import socket_handlers as socket_mod
from app.auth_v3.identity_service import IdentityService
from app.auth_v3.models import Principal
from app.db.base import Base
from app.db.repositories.telegram_repo import TelegramAccountRepository
from app.db.session import get_db
from app.main import SensitiveDataFilter, app
from app.models import UploadStatus
from app.routes import proxy_vlc, settings as settings_route, upload as upload_route
from app.security_utils import safe_resolve_under, sanitize_safe_filename, validate_public_http_url
from app.services.cinema_catalog import CinemaCatalog
from app.services.fast_stream_engine import SLICE_SIZE, FastStreamEngine, MediaStreamSession
from app.services.queue_manager import QueueManager, UploadItem
from app.services.speed_limiter import SpeedLimiter
from app.services.stream_cache import BLOCKS_DIR, StreamCacheManager
from app.services.uploader import send_file_to_telegram
from app.telegram.link_service import LinkAttempt, TelegramLinkService

ROOT_DIR = Path(__file__).resolve().parent.parent.parent


def _make_fake_request(
    *,
    host: str = "203.0.113.10",
    headers: dict | None = None,
    cookies: dict | None = None,
    query_params: dict | None = None,
    path: str = "/api/chats",
    method: str = "GET",
    principal=None,
):
    return SimpleNamespace(
        client=SimpleNamespace(host=host),
        headers=headers or {},
        cookies=cookies or {},
        query_params=query_params or {},
        scope={"method": method, "path": path},
        url=SimpleNamespace(scheme="http"),
        state=SimpleNamespace(principal=principal),
    )


def test_tg_session_length_bypass_rejected(monkeypatch):
    """C1 & M6: Arbitrary >=32-char tg_session cookies and test hostnames without test env are rejected."""
    monkeypatch.setattr(auth_mod, "API_AUTH_TOKEN", "prod-secret-token")
    monkeypatch.setattr(auth_mod, "ENABLE_API_AUTH", True)

    fake_session_cookie = "x" * 64
    req = _make_fake_request(
        host="203.0.113.10",
        cookies={"tg_session": fake_session_cookie},
        principal=None,
    )
    assert auth_mod.is_authenticated(req) is False

    # Validated principal attached on request.state authorizes the request
    req.state.principal = Principal(
        user_id=uuid.uuid4(),
        role="user",
        display_name="alice",
        session_id=uuid.uuid4(),
    )
    assert auth_mod.is_authenticated(req) is True

    # Socket auth must likewise reject unverified >=32-char tg_session cookies
    environ = {
        "REMOTE_ADDR": "203.0.113.10",
        "HTTP_COOKIE": f"tg_session={fake_session_cookie}",
        "QUERY_STRING": "",
    }
    assert socket_mod.verify_socket_auth(environ) is False

    # Loopback bypass must ignore spoofed RFC 7239 Forwarded headers and require test env for testserver
    monkeypatch.setenv("ENABLE_LEGACY_LOOPBACK", "true")
    monkeypatch.setattr("app.config.ENABLE_LEGACY_LOOPBACK", True)
    monkeypatch.setattr("app.config.MULTI_TENANT_STREAMING_ENABLED", False)

    proxied_req = _make_fake_request(host="127.0.0.1", headers={"forwarded": "for=203.0.113.10"})
    assert auth_mod.is_loopback_request(proxied_req) is False

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("TG_TEST_MODE", raising=False)
    spoofed_testserver_req = _make_fake_request(host="testserver")
    assert auth_mod.is_loopback_request(spoofed_testserver_req) is False


@pytest.mark.asyncio
async def test_v3_register_non_admin_no_api_cookie_or_session_hijack(monkeypatch, tmp_path):
    """C2: Public v3 user registration never receives API_AUTH_TOKEN cookie or adopts server Telegram session."""
    db_file = tmp_path / "test_remediation_v3.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async def _override_get_db():
        async with session_maker() as s:
            yield s

    monkeypatch.setattr(auth_mod, "API_AUTH_TOKEN", "master-admin-secret")
    monkeypatch.setenv("ALLOW_PUBLIC_REGISTRATION", "false")
    app.dependency_overrides[get_db] = _override_get_db

    fake_legacy_client = MagicMock()
    fake_legacy_client.is_connected.return_value = True
    fake_legacy_client.is_user_authorized = AsyncMock(return_value=True)
    fake_legacy_client.session.save.return_value = "1BQANOTE_FAKE_SESSION"

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as ac:
            # 1. Blocked non-loopback registration when public signup is disabled
            blocked = await ac.post(
                "/api/v3/auth/register",
                headers={"X-Forwarded-For": "203.0.113.9"},
                json={"username": "attacker", "password": "Password123!"},
            )
            assert blocked.status_code == 403

            # 2. Explicitly enabled public signup creates role='user' without master cookie or session adoption
            monkeypatch.setenv("ALLOW_PUBLIC_REGISTRATION", "true")
            with patch("app.telegram_client.TelegramClientManager.get_client", return_value=fake_legacy_client):
                res = await ac.post(
                    "/api/v3/auth/register",
                    json={"username": "standard_user", "password": "Password123!"},
                )

            assert res.status_code == 201
            payload = res.json()
            assert payload["role"] == "user"
            assert "tg_api_token" not in res.cookies
            assert "tg_session" in res.cookies

            async with session_maker() as check_db:
                accounts = await TelegramAccountRepository(check_db).list_user_accounts(
                    uuid.UUID(payload["user_id"])
                )
                assert accounts == []
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


@pytest.mark.asyncio
async def test_settings_masks_secrets_and_requires_admin(monkeypatch):
    """C5: Non-admin principals cannot read/edit settings, and secret values are masked."""
    non_admin_req = _make_fake_request(
        host="127.0.0.1",
        principal=Principal(user_id=uuid.uuid4(), role="user", display_name="viewer", session_id=uuid.uuid4()),
    )
    with pytest.raises(HTTPException) as exc_info:
        await auth_mod.verify_admin_auth(non_admin_req)
    assert exc_info.value.status_code == 403

    monkeypatch.setattr(
        settings_route,
        "get_env_dict",
        lambda: {
            "TG_API_ID": "999999",
            "TG_API_HASH": "0123456789abcdef0123456789abcdef",
            "TG_BOT_TOKEN": "123456:ABCDEF_SECRET_TOKEN",
        },
    )
    with patch("app.services.app_settings_store.get_all_settings", return_value={}):
        res = await settings_route.get_settings()

    assert res["TG_API_ID"] == "999999"
    assert "0123456789" not in res["TG_API_HASH"]
    assert "••••" in res["TG_API_HASH"]
    assert "ABCDEF" not in res["TG_BOT_TOKEN"]
    assert "••••" in res["TG_BOT_TOKEN"]

    saved_calls = []
    monkeypatch.setattr(settings_route, "save_env_dict", lambda data: saved_calls.append(data))
    req_body = settings_route.SettingsUpdateRequest(
        settings={
            "TG_API_HASH": res["TG_API_HASH"],
            "TG_BOT_TOKEN": res["TG_BOT_TOKEN"],
            "PORT": "8090",
        }
    )
    with patch("app.services.app_settings_store.set_many_settings"):
        await settings_route.update_settings(req_body)
    assert saved_calls and "TG_API_HASH" not in saved_calls[0] and "TG_BOT_TOKEN" not in saved_calls[0]
    assert saved_calls[0]["PORT"] == "8090"


def test_sensitive_data_filter_redacts_cookies_and_tokens():
    """C5: Log filter strips session_token, cookies, and X-Device-Token headers."""
    flt = SensitiveDataFilter()
    rec = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="GET /dl/1/2?session_token=secret64value Cookie: tg_session=abc123; tg_api_token=masterkey X-Device-Token: devtok",
        args=(),
        exc_info=None,
    )
    assert flt.filter(rec) is True
    for leaked in ("secret64value", "abc123", "masterkey", "devtok"):
        assert leaked not in rec.msg


@pytest.mark.asyncio
async def test_ssrf_and_path_traversal_guards(tmp_path):
    """C3: Block internal/loopback/metadata SSRF URLs and keep upload/cache paths confined."""
    bad_urls = [
        "http://127.0.0.1:8088/api/settings",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.1/internal",
        "http://localhost/health",
        "http://metadata.google.internal/",
        "http://user:pass@8.8.8.8/file",
        "file:///etc/passwd",
    ]
    for url in bad_urls:
        with pytest.raises(ValueError):
            await validate_public_http_url(url)

    assert sanitize_safe_filename("../../etc/passwd") == "passwd"
    with pytest.raises(ValueError):
        safe_resolve_under(tmp_path, "..", "escape.txt")

    _, safe_name, resolved_path = upload_route._resolve_temp_upload_path("../../evil", "../payload.bin")
    assert safe_name == "payload.bin"
    assert resolved_path.is_relative_to(upload_route.TEMP_UPLOAD_DIR.resolve())

    mgr = StreamCacheManager.get_instance()
    assert mgr.put_slice("../../etc", 42, 0, b"payload") is True
    clean_cid = mgr._sanitize_id("../../etc")
    cache_target = safe_resolve_under(BLOCKS_DIR, f"{clean_cid}_42_slice_0_{len(b'payload')}.bin")
    assert cache_target.is_relative_to(BLOCKS_DIR.resolve())
    cache_target.unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_cinema_catalog_fetch_and_vlc_batch_no_nameerror(monkeypatch):
    """H1, H2, M6: Catalog refresh defines new_videos_map and launch_vlc_batch has no NameError."""
    catalog = CinemaCatalog()
    fake_msg = SimpleNamespace(
        id=101,
        date=datetime.fromtimestamp(1700000000, tz=timezone.utc),
        message="",
        file=SimpleNamespace(name="Example.Movie.2025.1080p.mkv", size=1024 * 1024, mime_type="video/x-matroska", duration=120, width=1920, height=1080),
        media=SimpleNamespace(document=SimpleNamespace(attributes=[], thumbs=[])),
    )
    fake_client = MagicMock()
    fake_client.is_connected.return_value = True
    fake_client.is_user_authorized = AsyncMock(return_value=True)
    fake_client.session = SimpleNamespace(user_id=123456)
    fake_client.get_messages = AsyncMock(side_effect=[[fake_msg], [], []])

    with patch("app.services.cinema_catalog.resolve_telegram_entity", new=AsyncMock(return_value=123456)), \
         patch("app.services.cinema_catalog.get_cinema_cached_videos_db", new=AsyncMock(return_value=None)), \
         patch("app.services.cinema_catalog.save_cinema_cached_videos_db", new=AsyncMock()):
        res = await catalog._fetch_and_cache(fake_client, "me", limit=100)
    assert res["count"] == 1
    assert res["videos"][0]["message_id"] == 101

    fake_proc = MagicMock()
    fake_proc.pid = 43210
    fake_proc.wait = MagicMock(return_value=0)
    local_req = _make_fake_request(host="127.0.0.1")
    with patch("app.routes.proxy_vlc.shutil.which", return_value="/usr/bin/vlc"), \
         patch("app.routes.proxy_vlc.get_desktop_env", return_value={}), \
         patch("app.routes.proxy_vlc.subprocess.Popen", return_value=fake_proc):
        vlc_res = await proxy_vlc.launch_vlc_batch(
            {"items": [{"chat_id": "12345", "message_id": 7, "filename": "Ep01.mp4"}], "title": "Season 1"},
            local_req,
        )
    assert vlc_res["success"] is True

    # M6: Forwarded header must be rejected on desktop VLC batch launch too
    forwarded_req = _make_fake_request(host="127.0.0.1", headers={"forwarded": "for=198.51.100.2"})
    with pytest.raises(HTTPException) as exc:
        await proxy_vlc.launch_vlc_batch({"items": [{"chat_id": "12345", "message_id": 7}]}, forwarded_req)
    assert exc.value.status_code == 403


def test_webauthn_expected_origins_include_default_port_8088(monkeypatch):
    """H4: WebAuthn expected origins cover default serving port 8088 and Vite dev port 5173."""
    monkeypatch.delenv("WEBAUTHN_ORIGIN", raising=False)
    origins = IdentityService._expected_webauthn_origins()
    assert "http://localhost:8088" in origins
    assert "http://127.0.0.1:8088" in origins
    assert "http://localhost:5173" in origins


@pytest.mark.asyncio
async def test_speed_limiter_and_paused_scheduled_queue_resume(tmp_path):
    """H5: SpeedLimiter handles chunks > cap/sec without deadlock, and paused scheduled tasks re-queue."""
    limiter = SpeedLimiter(limit_mb_s=0.5, load_persisted=False)
    # Ask for 600KB when 1-sec bucket cap is ~524KB: must complete via piecewise acquisition
    await asyncio.wait_for(limiter.acquire(600 * 1024), timeout=2.0)

    qm = QueueManager()
    sample = tmp_path / "sched.bin"
    sample.write_bytes(b"abc")
    item = UploadItem(
        task_id="sched-task-1",
        file_path=sample,
        original_filename="sched.bin",
        chat_id="me",
        scheduled_at=9999999999.0,
    )
    item.status = UploadStatus.SCHEDULED
    qm.tasks[item.id] = item

    assert qm.pause_task(item.id) is True
    assert item.status == UploadStatus.PAUSED
    assert qm.resume_task(item.id) is True
    assert item.status == UploadStatus.QUEUED
    assert qm.queue.qsize() == 1


@pytest.mark.asyncio
async def test_uploader_retry_preserves_thumbnail_until_completion(tmp_path):
    """H5: Generated thumbnail must survive failed retry attempt 1 and be unlinked only after retry loop exits."""
    video_file = tmp_path / "clip.mp4"
    video_file.write_bytes(b"\x00" * 1024)
    thumb_file = tmp_path / "thumb.jpg"
    thumb_file.write_bytes(b"FAKEJPEG")

    fake_client = MagicMock()
    fake_client.send_file = AsyncMock(return_value=SimpleNamespace(id=555))
    thumb_exists_per_attempt = []

    async def _upload_side_effect(**kwargs):
        thumb_exists_per_attempt.append(thumb_file.exists())
        if len(thumb_exists_per_attempt) == 1:
            raise RuntimeError("transient network drop")
        return MagicMock()

    with patch("app.services.uploader.detect_mime", return_value="video/mp4"), \
         patch("app.services.uploader.categorize_file", return_value="video"), \
         patch("app.services.uploader.probe_video_metadata_async", new=AsyncMock(return_value=(10, 1280, 720))), \
         patch("app.services.uploader.generate_video_thumbnail", new=AsyncMock(return_value=thumb_file)), \
         patch("app.services.uploader.upload_file_turbo", side_effect=_upload_side_effect), \
         patch("asyncio.sleep", new=AsyncMock()):
        msg = await send_file_to_telegram(fake_client, video_file, "me", send_as="media", max_retries=2)

    assert msg.id == 555
    assert thumb_exists_per_attempt == [True, True]
    assert not thumb_file.exists()


@pytest.mark.asyncio
async def test_fast_stream_engine_assembles_1mb_slice_from_512kb_chunks():
    """H6: Streaming two aligned 512KB chunks stores a complete 1MB SLICE_SIZE slice in RAM."""
    engine = FastStreamEngine()
    session = MediaStreamSession("12345", 99, 2 * SLICE_SIZE, "movie.mp4")

    half = b"A" * (SLICE_SIZE // 2)
    second_half = b"B" * (SLICE_SIZE // 2)

    async def _fake_iter_download(*args, **kwargs):
        yield half
        yield second_half

    fake_client = MagicMock()
    fake_client.iter_download = _fake_iter_download
    fake_msg = SimpleNamespace(media=MagicMock())

    chunks = []
    with patch("app.services.fast_stream_engine.rate_governor.acquire_chunk_slot", new=AsyncMock()):
        async for chunk in engine.stream_parallel_mtproto(fake_client, fake_msg, start=0, length=SLICE_SIZE, session=session):
            chunks.append(chunk)

    assert b"".join(chunks) == half + second_half
    assert 0 in session.memory_slices
    assert len(session.memory_slices[0]) == SLICE_SIZE
    assert session.memory_slices[0] == half + second_half


@pytest.mark.asyncio
async def test_link_service_prunes_stale_attempts(tmp_path):
    """L1: Expired link attempts are pruned when new link attempts start."""
    db_file = tmp_path / "test_remediation_link.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    stale_id = uuid.uuid4()
    TelegramLinkService._attempts[stale_id] = LinkAttempt(
        id=stale_id,
        user_id=uuid.uuid4(),
        role="primary",
        state="EXPIRED",
        created_at=1.0,
        expires_at=2.0,
    )

    fake_qr = SimpleNamespace(url="tg://login?token=abc")
    fake_client = MagicMock()
    fake_client.connect = AsyncMock()
    fake_client.is_connected.return_value = False
    fake_client.qr_login = AsyncMock(return_value=fake_qr)

    created_attempt = None
    try:
        with patch("app.telegram.link_service.get_sessionmaker", return_value=session_maker), \
             patch("app.telegram.link_service.TelegramClient", return_value=fake_client), \
             patch.object(TelegramLinkService, "_run_qr_lifecycle", new=AsyncMock()):
            created_attempt = await TelegramLinkService.start_link_attempt(uuid.uuid4(), role="primary")
            if created_attempt and created_attempt._task:
                await created_attempt._task

        assert stale_id not in TelegramLinkService._attempts
        assert created_attempt is not None and created_attempt.id in TelegramLinkService._attempts
    finally:
        TelegramLinkService._attempts.pop(stale_id, None)
        if created_attempt is not None:
            TelegramLinkService._attempts.pop(created_attempt.id, None)
        await engine.dispose()


def test_desktop_and_deploy_hardening_configs():
    """M5: Verify CLI stopper, uninstall script, and render.yaml multi-tenant Rust alignment."""
    run_py = (ROOT_DIR / "backend" / "run.py").read_text(encoding="utf-8")
    assert 'pgrep", "-f", "backend/run.py"' not in run_py
    assert 'pkill", "-f", "tg-rust-core"' not in run_py

    render_yaml = (ROOT_DIR / "render.yaml").read_text(encoding="utf-8")
    assert "RUST_MULTI_TENANT_ENABLED" in render_yaml
    assert 'value: "true"' in render_yaml.split("RUST_MULTI_TENANT_ENABLED", 1)[1][:40]

    uninstall_sh = (ROOT_DIR / "linux" / "uninstall.sh").read_text(encoding="utf-8")
    assert "tg-power-suite-tray.service" in uninstall_sh
    assert "tg-power-suite-tray.desktop" in uninstall_sh
