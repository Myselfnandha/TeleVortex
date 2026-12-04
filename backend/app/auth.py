import os
import hmac
import secrets
from fastapi import Request, HTTPException
from typing import Optional

from app.config import (
    DATA_DIR,
    MULTI_TENANT_STREAMING_ENABLED,
    ENABLE_LEGACY_LOOPBACK,
)


def _get_or_create_local_app_token() -> str:
    """
    Returns explicit API_AUTH_TOKEN if configured; otherwise generates and persists
    an installation-scoped secret in DATA_DIR/.app_auth_token for zero-config security.
    During automated pytest runs without an explicit token, returns '' so unit tests
    control auth state deterministically via env/monkeypatch.
    """
    env_token = os.getenv("API_AUTH_TOKEN", "").strip()
    if env_token:
        return env_token
    if os.getenv("PYTEST_CURRENT_TEST") or os.getenv("TG_TEST_MODE", "").lower() in ("1", "true", "yes"):
        return ""
    token_file = DATA_DIR / ".app_auth_token"
    try:
        if token_file.exists():
            content = token_file.read_text(encoding="utf-8").strip()
            if content:
                return content
    except Exception:
        pass
    new_token = secrets.token_hex(32)
    try:
        token_file.parent.mkdir(parents=True, exist_ok=True)
        token_file.write_text(new_token, encoding="utf-8")
        os.chmod(token_file, 0o600)
    except Exception:
        pass
    return new_token


API_AUTH_TOKEN = _get_or_create_local_app_token()
ENABLE_API_AUTH = os.getenv("ENABLE_API_AUTH", "false").lower() in ("1", "true", "yes")


def is_direct_loopback_client(request: Request) -> bool:
    """
    Returns True only if the TCP peer is local loopback (127.0.0.1 / ::1 / localhost)
    and no proxy/tunnel forwarding headers are present.
    """
    for header in (
        "cf-connecting-ip",
        "x-forwarded-for",
        "x-real-ip",
        "forwarded",
        "via",
        "true-client-ip",
        "x-client-ip",
        "x-forwarded-host",
    ):
        if header in request.headers:
            return False

    client_host = getattr(request.client, "host", None) if request.client else None
    is_test_env = bool(os.getenv("PYTEST_CURRENT_TEST")) or os.getenv("TG_TEST_MODE", "").lower() in ("1", "true", "yes")
    allowed_hosts = ("127.0.0.1", "::1", "localhost", "testserver", "testclient") if is_test_env else ("127.0.0.1", "::1", "localhost")
    return client_host in allowed_hosts


def is_loopback_request(request: Request) -> bool:
    """
    Checks if the request is strictly from local loopback (127.0.0.1 / ::1 / localhost)
    and did NOT arrive through an external proxy, tunnel, or forwarded header.
    Test client hosts are accepted only during test execution.
    When ENABLE_LEGACY_LOOPBACK is False or MULTI_TENANT_STREAMING_ENABLED is True,
    loopback bypass is disabled to enforce strict tenant authentication.
    """
    from app.config import ENABLE_LEGACY_LOOPBACK, MULTI_TENANT_STREAMING_ENABLED
    if not ENABLE_LEGACY_LOOPBACK or MULTI_TENANT_STREAMING_ENABLED:
        return False
    return is_direct_loopback_client(request)


def is_authenticated(request: Request) -> bool:
    """
    Validates whether the incoming request contains a valid API authentication token.
    Token can be supplied via:
    1. Authorization: Bearer <token>
    2. Header X-API-Key: <token>
    3. Query parameter ?token=<token>
    """
    token_to_check = API_AUTH_TOKEN
    is_loopback = is_loopback_request(request)

    # VLC and native mobile players cannot reliably attach custom auth headers. Accept a
    # short-lived capability only for GET/HEAD requests to one exact /dl/{chat}/{message}
    # resource. It cannot authorize API routes, transmux endpoints, or another media item.
    req_method = request.scope.get("method", "GET") if hasattr(request, "scope") else getattr(request, "method", "GET")
    grant_token = request.query_params.get("grant") or request.query_params.get("playback_token", "")

    if req_method in ("GET", "HEAD"):
        path = request.scope.get("path", "") if hasattr(request, "scope") else getattr(request, "path", "")
        parts = path.split("/")
        media_identity = None
        is_download_path = False
        if (path.startswith("/dl/") or path.startswith("/stream/")) and len(parts) >= 4 and parts[2] and parts[3].isdigit():
            media_identity = (parts[2], int(parts[3]))
            is_download_path = path.startswith("/dl/")
        elif path.startswith("/api/media/subtitles/download/") and len(parts) >= 7 and parts[5] and parts[6].isdigit():
            media_identity = (parts[5], int(parts[6]))
            is_download_path = True
        elif (
            path.startswith("/api/media/subtitles/")
            and len(parts) >= 7
            and parts[4] not in ("status", "prefetch", "download")
            and parts[5].isdigit()
            and (parts[6].endswith(".vtt") or parts[6].endswith(".srt"))
        ):
            media_identity = (parts[4], int(parts[5]))

        if grant_token:
            # When an explicit grant token is supplied, it MUST be valid for this media identity.
            # Never bypass validation on loopback if an invalid/revoked grant token was provided.
            if media_identity:
                from app.auth_v3.models import Principal
                tenant_id = None
                raw_principal = getattr(getattr(request, "state", None), "principal", None)
                if isinstance(raw_principal, Principal):
                    tenant_id = raw_principal.user_id
                dot_count = grant_token.count(".")
                if dot_count == 1:
                    try:
                        from app.services.playback_grants import playback_grant_service
                        grant = playback_grant_service.verify_grant(
                            grant_token,
                            media_identity[0],
                            media_identity[1],
                            operation="download" if is_download_path else "stream",
                        )
                        if grant is None and is_download_path and not request.query_params.get("download"):
                            # Streaming players (VLC / mobile / playback_grants_v3 download_url) use /dl/ with default stream grants
                            grant = playback_grant_service.verify_grant(
                                grant_token,
                                media_identity[0],
                                media_identity[1],
                                operation="stream",
                            )
                        if grant and (tenant_id is None or grant.user_id == tenant_id):
                            request.state.grant = grant
                            return True
                    except Exception:
                        pass

                if dot_count in (4, 5) or dot_count != 1:
                    try:
                        import uuid as _uuid_mod
                        from app.services.playback_grants import TenantPlaybackGrant
                        from app.services.vlc_playback import playback_grants
                        vlc_grant = playback_grants.verify(
                            grant_token, media_identity[0], media_identity[1], tenant_id=tenant_id
                        )
                        if vlc_grant is not None:
                            if vlc_grant.tenant_id:
                                try:
                                    parsed_uid = _uuid_mod.UUID(str(vlc_grant.tenant_id))
                                    request.state.grant = TenantPlaybackGrant(
                                        grant_id=vlc_grant.grant_id,
                                        user_id=parsed_uid,
                                        chat_id=vlc_grant.chat_id,
                                        message_id=vlc_grant.message_id,
                                        operation="all",
                                        account_id=None,
                                        created_at=vlc_grant.created_at,
                                        expires_at=vlc_grant.expires_at or 0.0,
                                        revoked=vlc_grant.revoked,
                                    )
                                except ValueError:
                                    pass
                            return True
                    except Exception:
                        pass
            return False

        if not token_to_check and not ENABLE_API_AUTH and is_loopback and path.startswith(("/dl/", "/stream/")):
            return True

    if grant_token:
        # A grant token was supplied but did not validate as a media capability
        return False

    if _get_verified_principal(request) is not None:
        return True

    if not token_to_check and not ENABLE_API_AUTH and is_loopback:
        return True

    if not token_to_check:
        # Non-loopback request or auth enabled, but server has no secret token configured
        return False

    # 1. Bearer Header (constant-time check against character-by-character timing leak)
    from app.services.lan_devices import verify_device_token
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        client_token = auth_header[7:].strip()
        if hmac.compare_digest(client_token, token_to_check):
            return True
        if client_token.startswith("tvlan_") and verify_device_token(client_token) is not None:
            return True

    # 2. X-API-Key Header
    api_key_header = request.headers.get("X-API-Key", "").strip()
    if api_key_header:
        if hmac.compare_digest(api_key_header, token_to_check):
            return True
        if api_key_header.startswith("tvlan_") and verify_device_token(api_key_header) is not None:
            return True

    # 3. Query Parameter
    query_token = request.query_params.get("token", "").strip()
    if query_token and hmac.compare_digest(query_token, token_to_check):
        return True

    # 4. Cookie tg_api_token, tg_lan_device, or tg_device_token
    cookie_token = request.cookies.get("tg_api_token", "").strip()
    if cookie_token and hmac.compare_digest(cookie_token, token_to_check):
        return True

    cookie_lan = request.cookies.get("tg_lan_device", "").strip()
    if cookie_lan and verify_device_token(cookie_lan) is not None:
        return True

    cookie_dev = request.cookies.get("tg_device_token", "").strip()
    if cookie_dev and hmac.compare_digest(cookie_dev, token_to_check):
        return True

    return False


def _get_verified_principal(request: Request):
    """Returns validated v3 Principal attached to request.state, ignoring MagicMock/untyped stand-ins."""
    from app.auth_v3.models import Principal
    candidate = getattr(getattr(request, "state", None), "principal", None)
    return candidate if isinstance(candidate, Principal) else None


async def resolve_v3_principal(request: Request):
    """
    Resolves and attaches request.state.principal from a cryptographically hashed v3 session token.
    Returns None if absent or invalid.
    """
    existing = _get_verified_principal(request)
    if existing is not None:
        return existing

    raw_v3_token = None
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        raw_v3_token = auth_header[7:].strip()
    elif "tg_session" in request.cookies:
        raw_v3_token = request.cookies["tg_session"].strip()
    elif "session_token" in request.query_params:
        raw_v3_token = request.query_params["session_token"].strip()

    if not raw_v3_token:
        return None
    if API_AUTH_TOKEN and hmac.compare_digest(raw_v3_token, API_AUTH_TOKEN):
        return None

    try:
        from app.auth_v3.session_service import SessionService
        from app.db.session import get_sessionmaker
        import app.config as cfg
        session_maker = get_sessionmaker()
        async with session_maker() as db_session:
            principal = await SessionService.validate_session(db_session, raw_v3_token)
            await db_session.commit()
            if principal:
                if cfg.DEVICE_VERIFICATION_REQUIRED and not principal.is_device_verified:
                    return None
                request.state.principal = principal
                return principal
    except Exception:
        pass
    return None


async def verify_auth(request: Request):
    """
    FastAPI dependency for private APIs, playback controls, cache mutations, and system actions.
    Authentication is required if:
    1. API_AUTH_TOKEN is configured, OR
    2. ENABLE_API_AUTH is true, OR
    3. The request is non-loopback (LAN, Cloudflare tunnel, remote proxy)
    """
    # 1. Attempt to resolve v3 multi-tenant session token
    if await resolve_v3_principal(request):
        return

    grant_token = request.query_params.get("grant") or request.query_params.get("playback_token", "")
    is_loopback = is_loopback_request(request)
    must_authenticate = bool(API_AUTH_TOKEN) or ENABLE_API_AUTH or not is_loopback or bool(grant_token)

    if must_authenticate:
        # A valid media-scoped playback capability is also an authentication credential
        # for its single media resource, including when the permanent API token is unset.
        if is_authenticated(request):
            return
        if grant_token:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Playback token is invalid, expired, or revoked."
            )
        if not API_AUTH_TOKEN:
            # Non-loopback / remote access attempted without configured API_AUTH_TOKEN
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Non-loopback or remote requests require API_AUTH_TOKEN to be configured on the server or a valid media playback link."
            )
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: Valid API authentication token required."
        )


async def verify_admin_auth(request: Request):
    """
    FastAPI dependency for server-administration endpoints (settings, tunnel, reverse proxy).
    Multi-tenant v3 callers must possess the 'admin' role; legacy single-tenant operator tokens
    remain valid when no v3 principal is attached.
    """
    await verify_auth(request)
    principal = _get_verified_principal(request)
    if principal is not None and principal.role != "admin":
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Administrator privileges required."
        )
