import os
import stat
from pathlib import Path
from unittest.mock import patch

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
    mode = stat.S_IMODE(token_file.stat().st_mode)
    assert mode == 0o600


@pytest.mark.asyncio
async def test_loopback_auto_cookie_and_lan_pairing(monkeypatch):
    import app.auth as auth_mod
    from app.main import app

    monkeypatch.setattr(auth_mod, "API_AUTH_TOKEN", "local-auto-secret-token-12345")
    monkeypatch.setattr("app.config.ENABLE_LEGACY_LOOPBACK", True)
    monkeypatch.setattr("app.config.MULTI_TENANT_STREAMING_ENABLED", False)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as ac:
        # 1. Remote/forwarded client does NOT get auto-authenticated
        remote_status = await ac.get(
            "/api/auth/device/status",
            headers={"X-Forwarded-For": "192.168.1.50"},
        )
        assert remote_status.status_code == 200
        assert remote_status.json()["authenticated"] is False
        assert "tg_api_token" not in remote_status.cookies

        # 2. Direct loopback client auto-receives HttpOnly tg_api_token cookie
        local_status = await ac.get("/api/auth/device/status")
        assert local_status.status_code == 200
        payload = local_status.json()
        assert payload["authenticated"] is True
        assert payload["auto_authenticated"] is True
        assert local_status.cookies.get("tg_api_token") == "local-auto-secret-token-12345"

        # 3. Host generates a one-time 6-digit LAN pairing code
        pair_code_res = await ac.post(
            "/api/auth/lan/pair-code",
            headers={"Authorization": "Bearer local-auto-secret-token-12345"},
        )
        assert pair_code_res.status_code == 200
        code = pair_code_res.json()["code"]
        assert len(code) == 6 and code.isdigit()

        # 4. LAN client exchanges the code for an HttpOnly cookie (avoiding anti-brute-force delay? no, 0.25s is fast)
        pair_res = await ac.post(
            "/api/auth/lan/pair",
            headers={"X-Forwarded-For": "192.168.1.50"},
            json={"code": code},
        )
        assert pair_res.status_code == 200
        assert pair_res.cookies.get("tg_api_token") == "local-auto-secret-token-12345"

        # 5. Reusing the same one-time code fails
        reuse_res = await ac.post(
            "/api/auth/lan/pair",
            headers={"X-Forwarded-For": "192.168.1.50"},
            json={"code": code},
        )
        assert reuse_res.status_code == 401
