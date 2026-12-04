import stat
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient


@pytest.mark.asyncio
async def test_zero_config_token_creation_and_persistence(tmp_path: Path, monkeypatch):
    import app.auth as auth_mod

    monkeypatch.delenv("API_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("TG_TEST_MODE", raising=False)
    monkeypatch.setattr(auth_mod, "DATA_DIR", tmp_path)

    tok1 = auth_mod._get_or_create_local_app_token()
    tok2 = auth_mod._get_or_create_local_app_token()

    assert len(tok1) == 64
    assert tok1 == tok2
    token_file = tmp_path / ".app_auth_token"
    assert token_file.exists()
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600


@pytest.mark.asyncio
async def test_loopback_auto_cookie_with_legacy_loopback_disabled(monkeypatch):
    import app.auth as auth_mod
    from app.main import app

    monkeypatch.setattr(auth_mod, "API_AUTH_TOKEN", "local-host-secret-12345")
    monkeypatch.setattr("app.config.ENABLE_LEGACY_LOOPBACK", False)
    monkeypatch.setattr("app.config.MULTI_TENANT_STREAMING_ENABLED", False)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as ac:
        res = await ac.get("/api/auth/device/status")
        assert res.status_code == 200
        data = res.json()
        assert data["authenticated"] is True
        assert data["auto_authenticated"] is True
        assert data["is_loopback"] is True
        assert res.cookies.get("tg_api_token") == "local-host-secret-12345"

        # Forwarded/remote requests from a fresh client never get auto-authenticated
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as remote_ac:
        remote = await remote_ac.get("/api/auth/device/status", headers={"X-Forwarded-For": "203.0.113.10"})
        assert remote.status_code == 200
        assert remote.json()["authenticated"] is False
        assert "tg_api_token" not in remote.cookies


@pytest.mark.asyncio
async def test_scoped_revocable_lan_pairing_and_rate_limit(tmp_path: Path, monkeypatch):
    import app.auth as auth_mod
    import app.config as cfg
    import app.routes.auth as auth_route
    from app.main import app

    monkeypatch.setattr(cfg, "DATA_DIR", tmp_path)
    monkeypatch.setattr(auth_mod, "API_AUTH_TOKEN", "host-master-secret-99999")
    monkeypatch.setattr("app.config.ENABLE_LEGACY_LOOPBACK", False)
    monkeypatch.setattr("app.config.MULTI_TENANT_STREAMING_ENABLED", False)
    auth_route._failed_attempts.clear()
    auth_route._lan_pair_codes.clear()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as ac:
        # Generate two pairing codes on local host
        code1 = (
            await ac.post(
                "/api/auth/lan/pair-code",
                headers={"Authorization": "Bearer host-master-secret-99999"},
            )
        ).json()["code"]
        code2 = (
            await ac.post(
                "/api/auth/lan/pair-code",
                headers={"Authorization": "Bearer host-master-secret-99999"},
            )
        ).json()["code"]

        # Pair device 1
        p1 = await ac.post(
            "/api/auth/lan/pair",
            headers={"X-Forwarded-For": "192.168.1.50"},
            json={"code": code1},
        )
        assert p1.status_code == 200
        dev1_cookie = p1.cookies.get("tg_lan_device")
        assert dev1_cookie and dev1_cookie.startswith("tvlan_")
        assert dev1_cookie != "host-master-secret-99999"
        dev1_id = p1.json()["device"]["device_id"]

        # Pair device 2
        p2 = await ac.post(
            "/api/auth/lan/pair",
            headers={"X-Forwarded-For": "192.168.1.51"},
            json={"code": code2},
        )
        assert p2.status_code == 200
        dev2_cookie = p2.cookies.get("tg_lan_device")
        assert dev2_cookie and dev2_cookie != dev1_cookie

        # One-time code reuse fails
        reuse = await ac.post(
            "/api/auth/lan/pair",
            headers={"X-Forwarded-For": "192.168.1.52"},
            json={"code": code1},
        )
        assert reuse.status_code == 401

        # Both devices can access authenticated endpoint
        ok1 = await ac.get(
            "/api/auth/lan/devices",
            headers={"X-Forwarded-For": "192.168.1.50"},
            cookies={"tg_lan_device": dev1_cookie},
        )
        assert ok1.status_code == 200

        # Revoke device 1
        rev = await ac.post(
            f"/api/auth/lan/devices/{dev1_id}/revoke",
            headers={"Authorization": "Bearer host-master-secret-99999"},
        )
        assert rev.status_code == 200

        # Device 1 is now rejected, Device 2 still works
        denied1 = await ac.get(
            "/api/auth/lan/devices",
            headers={"X-Forwarded-For": "192.168.1.50"},
            cookies={"tg_lan_device": dev1_cookie},
        )
        assert denied1.status_code == 401

        still_ok2 = await ac.get(
            "/api/auth/lan/devices",
            headers={"X-Forwarded-For": "192.168.1.51"},
            cookies={"tg_lan_device": dev2_cookie},
        )
        assert still_ok2.status_code == 200

        # Rate limit check after 5 failed attempts
        auth_route._failed_attempts.clear()
        for _ in range(5):
            r = await ac.post(
                "/api/auth/lan/pair",
                headers={"X-Forwarded-For": "192.168.1.99"},
                json={"code": "000000"},
            )
            assert r.status_code == 401
        locked = await ac.post(
            "/api/auth/lan/pair",
            headers={"X-Forwarded-For": "192.168.1.99"},
            json={"code": "000000"},
        )
        assert locked.status_code == 429


def test_writable_user_data_root_resolution(tmp_path: Path, monkeypatch):
    import app.config as cfg

    monkeypatch.setenv("TELEVORTEX_DATA_DIR", str(tmp_path / "custom_data"))
    assert cfg._resolve_user_data_root() == (tmp_path / "custom_data").resolve()

    monkeypatch.delenv("TELEVORTEX_DATA_DIR", raising=False)
    monkeypatch.setattr(cfg, "IS_FROZEN", True)
    resolved = cfg._resolve_user_data_root()
    assert resolved != cfg.BACKEND_DIR
