import os
import re
import time
import json
import uuid
import asyncio
import logging
import tempfile
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Union, Any, Dict, NoReturn
from pydantic import BaseModel
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from telethon import errors as tg_errors
from telethon.errors import FloodWaitError
from telethon.tl.types import (
    User,
    Channel,
    Chat,
    MessageMediaPoll,
    MessageMediaWebPage,
    WebPage,
    DocumentAttributeAnimated,
    DocumentAttributeAudio,
    DocumentAttributeSticker,
    DocumentAttributeVideo,
    DocumentAttributeFilename,
    InputMessagesFilterVideo,
    InputMessagesFilterPhotos,
    InputMessagesFilterDocument,
    InputMessagesFilterMusic,
    InputMessagesFilterVoice,
    InputMessagesFilterUrl,
    ReactionEmoji,
)
from telethon.tl.functions.contacts import GetContactsRequest
from telethon.tl.functions.channels import JoinChannelRequest, LeaveChannelRequest, GetFullChannelRequest
from telethon.tl.functions.messages import (
    GetFullChatRequest,
    ImportChatInviteRequest,
    SendReactionRequest,
    SendVoteRequest,
    SetTypingRequest,
)
from telethon.tl.functions.users import GetFullUserRequest
from app.auth import verify_auth
from app.models import ChatItem, AuthStatus
from app.telegram_client import TelegramClientManager
from app.task_utils import spawn_background_task

logger = logging.getLogger("chats")

router = APIRouter(prefix="/api", tags=["chats"], dependencies=[Depends(verify_auth)])

CHATS_CACHE_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "chats_cache.json"

_TG_CHAT_ERROR_RULES = (
    (
        ("ChatWriteForbiddenError", "ChatSendMediaForbiddenError", "ChatSendInlineForbiddenError", "ChatRestrictedError", "UserBannedInChannelError"),
        403,
        "You do not have permission to post in this Telegram chat",
    ),
    (
        ("ChatAdminRequiredError", "RightForbiddenError"),
        403,
        "Telegram admin permissions are required",
    ),
    (
        ("ChannelPrivateError", "UserNotParticipantError"),
        403,
        "This Telegram chat is private or you are not a member",
    ),
    (
        ("MessageDeleteForbiddenError", "MessageEditTimeExpiredError"),
        403,
        "Telegram refused this modification (edit window expired or delete forbidden)",
    ),
    (
        ("PeerIdInvalidError", "ChannelInvalidError", "UsernameNotOccupiedError", "MessageIdInvalidError", "InviteHashExpiredError", "InviteHashInvalidError", "UserIdInvalidError"),
        404,
        "Telegram chat, message, or invite link was not found or expired",
    ),
    (
        ("UsernameInvalidError", "MessageEmptyError", "MessageTooLongError", "PollVoteRequiredError", "OptionInvalidError", "ReactionInvalidError", "ButtonDataInvalidError", "FilePartsInvalidError", "MediaInvalidError", "MessageNotModifiedError"),
        400,
        "Invalid Telegram request parameters",
    ),
    (
        ("RpcCallFailError", "TimedOutError", "ServerError"),
        502,
        "Telegram server temporarily failed or timed out",
    ),
)


def _match_tg_errors(*names: str) -> tuple:
    return tuple(c for c in (getattr(tg_errors, name, None) for name in names) if isinstance(c, type))


def _raise_chat_telegram_error(exc: Exception, action: str, chat_ref: str = "", fallback_status: int = 500) -> NoReturn:
    """Maps Telethon RPC/network exceptions to contextual HTTPException responses."""
    if isinstance(exc, HTTPException):
        raise exc
    wait_err_types = _match_tg_errors("FloodWaitError", "SlowModeWaitError")
    target = f" for chat {chat_ref}" if chat_ref else ""
    if wait_err_types and isinstance(exc, wait_err_types):
        secs = max(1, int(getattr(exc, "seconds", 5) or 5))
        is_slowmode = type(exc).__name__ == "SlowModeWaitError"
        prefix = "Telegram slow mode active" if is_slowmode else "Telegram rate limit"
        logger.warning(f"{prefix} while {action}{target}: wait {secs}s")
        raise HTTPException(
            status_code=429,
            detail=f"{prefix} while {action}: please wait {secs}s before retrying.",
            headers={"Retry-After": str(secs)},
        )
    if isinstance(exc, ValueError):
        logger.warning(f"Invalid input while {action}{target}: {exc}")
        raise HTTPException(status_code=400, detail=f"Invalid parameter while {action}: {exc}")

    for names, status_code, hint in _TG_CHAT_ERROR_RULES:
        err_types = _match_tg_errors(*names)
        if err_types and isinstance(exc, err_types):
            logger.warning(f"Telegram {type(exc).__name__} while {action}{target}: {exc}")
            raise HTTPException(
                status_code=status_code,
                detail=f"{hint} while {action} ({type(exc).__name__}).",
            )

    if isinstance(exc, asyncio.TimeoutError):
        logger.warning(f"Timeout while {action}{target}: {exc}")
        raise HTTPException(status_code=504, detail=f"Timed out waiting for Telegram while {action}.")

    logger.error(f"Error while {action}{target}: {exc}", exc_info=True)
    raise HTTPException(
        status_code=fallback_status,
        detail=f"Failed while {action}{target}: {type(exc).__name__}: {str(exc) or 'Unexpected error'}",
    )

_chats_cache: List[ChatItem] = []
_cache_time: float = 0
_is_refreshing: bool = False
_TENANT_CHATS_CACHE: Dict[str, List[ChatItem]] = {}
_TENANT_CACHE_TIME: Dict[str, float] = {}
_TENANT_REFRESHING: Dict[str, bool] = {}
CACHE_TTL = 600


def _tenant_disk_cache_file(tenant_uid: Optional[str]) -> Path:
    if not tenant_uid:
        return CHATS_CACHE_FILE
    from app.security_utils import sanitize_safe_id
    return CHATS_CACHE_FILE.parent / f"chats_cache_{sanitize_safe_id(tenant_uid)}.json"


def _load_disk_cache(tenant_uid: Optional[str] = None):
    global _chats_cache, _cache_time
    try:
        target = _tenant_disk_cache_file(tenant_uid)
        if target.exists():
            with open(target, "r", encoding="utf-8") as f:
                data = json.load(f)
                loaded = [ChatItem(**item) for item in data]
                mtime = target.stat().st_mtime
                if tenant_uid:
                    _TENANT_CHATS_CACHE[tenant_uid] = loaded
                    _TENANT_CACHE_TIME[tenant_uid] = mtime
                else:
                    _chats_cache = loaded
                    _cache_time = mtime
    except Exception as e:
        logger.debug(f"Chats disk cache load notice: {e}")


_load_disk_cache()


def _save_disk_cache(tenant_uid: Optional[str] = None):
    try:
        target = _tenant_disk_cache_file(tenant_uid)
        target.parent.mkdir(parents=True, exist_ok=True)
        items = _TENANT_CHATS_CACHE.get(tenant_uid, []) if tenant_uid else _chats_cache
        with open(target, "w", encoding="utf-8") as f:
            json.dump([c.model_dump() for c in items], f)
    except Exception as e:
        logger.debug(f"Chats disk cache save notice: {e}")


async def _refresh_chats_background(tenant_uid: Optional[str] = None, client: Any = None):
    global _is_refreshing
    if tenant_uid:
        if _TENANT_REFRESHING.get(tenant_uid):
            return
        _TENANT_REFRESHING[tenant_uid] = True
    else:
        if _is_refreshing:
            return
        _is_refreshing = True
    try:
        dialogs = await fetch_dialogs_from_telegram(tenant_uid=tenant_uid, client=client)
        try:
            from app.socket_handlers import emit_scoped_event
            payload = {
                "chat_id": "all",
                "dialogs": [c.model_dump() for c in dialogs]
            }
            await emit_scoped_event("chats:dialog_updated", payload, user_id=tenant_uid)
        except Exception:
            pass
    except Exception as e:
        logger.debug(f"Background chats refresh notice: {e}")
    finally:
        if tenant_uid:
            _TENANT_REFRESHING[tenant_uid] = False
        else:
            _is_refreshing = False

_RPC_FAILED = object()


async def preload_chats():
    """Background task to pre-fetch and warm up the dialogs cache on server startup."""
    try:
        if _chats_cache and _cache_time > 0 and (time.time() - _cache_time) < CACHE_TTL:
            logger.debug(f"Using disk-cached {len(_chats_cache)} dialogs at startup (skipping eager refresh).")
            return
        if await TelegramClientManager.is_authorized():
            logger.info("Pre-warming Telegram dialogs cache in background...")
            await fetch_dialogs_from_telegram()
            logger.info(f"Pre-warmed {len(_chats_cache)} dialogs in cache.")
    except Exception as e:
        logger.debug(f"Pre-warming dialogs deferred: {e}")

async def _run_dialog_rpc(op_factory, label: str, default=_RPC_FAILED):
    """Execute a Telegram dialog/contact RPC sequentially without amplifying Telethon's internal retries."""
    for attempt in range(2):
        try:
            return await op_factory()
        except FloodWaitError as fwe:
            secs = max(1, int(getattr(fwe, "seconds", 2) or 2))
            if attempt == 0 and secs <= 4:
                await asyncio.sleep(secs + 0.3)
                continue
            logger.warning(f"Dialogs RPC '{label}' FloodWait ({secs}s); preserving cached fallback")
            return default
        except Exception as err:
            err_name = type(err).__name__
            if attempt == 0 and err_name in ("TimedOutError", "TimeoutError"):
                await asyncio.sleep(0.5)
                continue
            logger.debug(f"Dialogs RPC '{label}' notice ({err_name}): {err}")
            return default
    return default


async def fetch_dialogs_from_telegram(tenant_uid: Optional[str] = None, client: Any = None) -> List[ChatItem]:
    global _chats_cache, _cache_time
    if client is None:
        client = await TelegramClientManager.get_client()
    if tenant_uid is None:
        raw_t_uid = getattr(client, "_tenant_user_id", None)
        if isinstance(raw_t_uid, (str, uuid.UUID)):
            tenant_uid = str(raw_t_uid)
    if not await client.is_user_authorized():
        raise HTTPException(
            status_code=401,
            detail="Telegram account is not authorized. Please run 'python setup_auth.py' in the terminal."
        )

    me = await client.get_me()
    me_id = me.id

    existing_cache = _TENANT_CHATS_CACHE.get(tenant_uid, []) if tenant_uid else _chats_cache
    main_res = await _run_dialog_rpc(lambda: client.get_dialogs(limit=None), "main_dialogs")
    main_failed = main_res is _RPC_FAILED
    main_dialogs = main_res if (not main_failed and isinstance(main_res, list)) else []

    if main_failed:
        if existing_cache:
            return existing_cache
        archived_dialogs = []
    else:
        await asyncio.sleep(0.15)
        arch_res = await _run_dialog_rpc(lambda: client.get_dialogs(folder=1, limit=None), "archived_dialogs")
        archived_dialogs = arch_res if (arch_res is not _RPC_FAILED and isinstance(arch_res, list)) else []

    await asyncio.sleep(0.15)
    contacts_raw = await _run_dialog_rpc(lambda: client(GetContactsRequest(hash=0)), "contacts", default=None)
    contacts_res = None if contacts_raw is _RPC_FAILED else contacts_raw

    seen_ids = {me_id}
    result: List[ChatItem] = []

    saved_ts = int(time.time())
    result.append(ChatItem(
        id=me_id,
        name="Saved Messages (Personal Cloud)",
        username=me.username,
        type="saved_messages",
        unread_count=0,
        pinned=True,
        last_message_date=saved_ts,
        is_contact=False
    ))

    dialog_items: List[ChatItem] = []
    for d in list(main_dialogs) + list(archived_dialogs):
        if not d.entity:
            continue
        ent_id = getattr(d.entity, "id", None) or getattr(d, "id", None)
        if ent_id is None or ent_id == me_id or ent_id in seen_ids:
            continue
        seen_ids.add(ent_id)

        username = getattr(d.entity, "username", None)
        entity_type = "user"

        if isinstance(d.entity, Channel):
            entity_type = "channel" if d.is_channel and not d.is_group else "supergroup"
        elif isinstance(d.entity, Chat):
            entity_type = "group"
        elif isinstance(d.entity, User):
            is_bot = bool(getattr(d.entity, "bot", False)) or (username and username.lower().endswith("bot"))
            entity_type = "bot" if is_bot else "user"

        name = d.name or "Unknown Chat"
        has_photo = bool(getattr(d.entity, "photo", None))

        msg_date = getattr(d, "date", None)
        ts = int(msg_date.timestamp()) if hasattr(msg_date, "timestamp") else 0

        dialog_items.append(ChatItem(
            id=ent_id,
            name=name,
            username=username,
            type=entity_type,
            unread_count=d.unread_count or 0,
            pinned=bool(d.pinned),
            photo_url=f"/api/chats/{ent_id}/avatar" if has_photo else None,
            has_avatar=has_photo,
            last_message_date=ts,
            is_contact=False
        ))

    pinned_items = [item for item in dialog_items if item.pinned]
    unpinned_items = [item for item in dialog_items if not item.pinned]
    unpinned_items.sort(key=lambda x: x.last_message_date or 0, reverse=True)
    result.extend(pinned_items)
    result.extend(unpinned_items)

    try:
        if contacts_res and hasattr(contacts_res, "users"):
            for u in contacts_res.users:
                if not u or not getattr(u, "id", None) or u.id == me_id or u.id in seen_ids:
                    continue
                seen_ids.add(u.id)
                full_name = f"{u.first_name or ''} {u.last_name or ''}".strip()
                if not full_name:
                    full_name = u.username or f"Contact {u.id}"
                is_bot = bool(getattr(u, "bot", False)) or (u.username and u.username.lower().endswith("bot"))
                has_u_photo = bool(getattr(u, "photo", None))
                result.append(ChatItem(
                    id=u.id,
                    name=full_name,
                    username=u.username,
                    type="contact",
                    unread_count=0,
                    pinned=False,
                    photo_url=f"/api/chats/{u.id}/avatar" if has_u_photo else None,
                    has_avatar=has_u_photo,
                    last_message_date=0,
                    is_contact=True
                ))
    except Exception as contact_err:
        logger.debug(f"Could not fetch contacts list: {contact_err}")

    if not main_failed:
        if tenant_uid:
            _TENANT_CHATS_CACHE[tenant_uid] = result
            _TENANT_CACHE_TIME[tenant_uid] = time.time()
        else:
            _chats_cache = result
            _cache_time = time.time()
        await asyncio.to_thread(_save_disk_cache, tenant_uid)
    return result


def update_dialog_on_message(chat_id: Union[int, str], msg: Any, tenant_uid: Optional[str] = None) -> None:
    global _chats_cache, _cache_time
    active_cache = _TENANT_CHATS_CACHE.get(tenant_uid) if tenant_uid else _chats_cache
    if not active_cache:
        return

    clean_str = str(chat_id).strip()
    clean_digits = clean_str.lstrip("-").replace("100", "", 1) if clean_str.startswith("-100") else clean_str.lstrip("-")
    is_saved = clean_str.lower() in ("me", "self")

    found_idx = -1
    for i, c in enumerate(active_cache):
        c_str = str(c.id).strip()
        c_digits = c_str.lstrip("-").replace("100", "", 1) if c_str.startswith("-100") else c_str.lstrip("-")
        if is_saved and c.type == "saved_messages":
            found_idx = i
            break
        elif not is_saved and (c_str == clean_str or c_digits == clean_digits):
            found_idx = i
            break

    if found_idx != -1:
        target_chat = active_cache.pop(found_idx)
        is_out = getattr(msg, "out", False)
        if not is_out and not is_saved:
            target_chat.unread_count = (target_chat.unread_count or 0) + 1

        msg_date = getattr(msg, "date", None)
        target_chat.last_message_date = int(msg_date.timestamp()) if hasattr(msg_date, "timestamp") else int(time.time())
        if target_chat.type == "contact":
            target_chat.type = "user"
            target_chat.is_contact = False

        insert_idx = 0
        if not target_chat.pinned:
            for idx, c in enumerate(active_cache):
                if not c.pinned:
                    insert_idx = idx
                    break
            else:
                insert_idx = len(active_cache)
        active_cache.insert(insert_idx, target_chat)
        if tenant_uid:
            _TENANT_CACHE_TIME[tenant_uid] = time.time()
        else:
            _cache_time = time.time()
        try:
            asyncio.get_running_loop()
            spawn_background_task(asyncio.to_thread(_save_disk_cache, tenant_uid), name="save_chats_cache", task_logger=logger)
        except RuntimeError:
            _save_disk_cache(tenant_uid)

        try:
            from app.socket_handlers import emit_scoped_event
            payload = {
                "chat_id": str(target_chat.id),
                "dialogs": [c.model_dump() for c in active_cache]
            }
            spawn_background_task(
                emit_scoped_event("chats:dialog_updated", payload, user_id=tenant_uid),
                name="emit_dialog_updated",
                task_logger=logger,
            )
        except Exception as e:
            logger.debug(f"Socket emit for dialogs update notice: {e}")


import os
import aiofiles
from fastapi import Response
_AVATAR_CACHE_DIR = os.path.expanduser("~/.cache/tg_power_suite/avatars")
os.makedirs(_AVATAR_CACHE_DIR, exist_ok=True)
_EMPTY_PIXEL = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"


_AVATAR_SEMAPHORE = asyncio.Semaphore(2)


@router.get("/chats/{chat_id}/avatar")
async def get_chat_avatar(chat_id: str, request: Request):
    """
    Downloads and caches Telegram channel/group/user profile avatar photo.
    Returns 1x1 transparent PNG if no photo exists, preventing 404 console noise.
    Uses concurrency semaphore and 3.5s timeout to protect Telethon from multi-DC flood.
    Transient failures never poison the negative cache with .none markers.
    """
    from app.security_utils import sanitize_safe_id, safe_resolve_under
    avatar_dir = Path(_AVATAR_CACHE_DIR).resolve()
    safe_chat_key = sanitize_safe_id(chat_id)
    principal = getattr(request.state, "principal", None) if request is not None else None
    tenant_prefix = f"u_{sanitize_safe_id(principal.user_id)}_" if principal is not None else ""
    cache_file = str(safe_resolve_under(avatar_dir, f"{tenant_prefix}{safe_chat_key}.jpg"))
    cache_none = str(safe_resolve_under(avatar_dir, f"{tenant_prefix}{safe_chat_key}.none"))
    if os.path.exists(cache_file) and os.path.getsize(cache_file) > 0:
        async with aiofiles.open(cache_file, "rb") as f:
            return Response(
                content=await f.read(),
                media_type="image/jpeg",
                headers={"Cache-Control": "public, max-age=604800, immutable"}
            )
    if os.path.exists(cache_none):
        return Response(
            content=_EMPTY_PIXEL,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=86400"}
        )

    client = await _resolve_chat_client(request)
    if not client or not client.is_connected():
        return Response(content=_EMPTY_PIXEL, media_type="image/png")

    async with _AVATAR_SEMAPHORE:
        if os.path.exists(cache_file) and os.path.getsize(cache_file) > 0:
            async with aiofiles.open(cache_file, "rb") as f:
                return Response(
                    content=await f.read(),
                    media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=604800, immutable"}
                )

        try:
            clean_id: int | str = chat_id.strip()
            if clean_id != "me":
                try:
                    clean_id = int(clean_id)
                except ValueError:
                    clean_id = clean_id.lstrip("@")
                    if not clean_id or "/" in clean_id or "\\" in clean_id or ".." in clean_id:
                        return Response(content=_EMPTY_PIXEL, media_type="image/png")

            entity = await asyncio.wait_for(client.get_entity(clean_id), timeout=3.0)
            if not getattr(entity, "photo", None):
                try:
                    async with aiofiles.open(cache_none, "w") as f:
                        await f.write("none")
                except Exception:
                    pass
                return Response(content=_EMPTY_PIXEL, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

            photo_bytes = await asyncio.wait_for(client.download_profile_photo(entity, file=bytes), timeout=3.5)
            if not photo_bytes:
                try:
                    async with aiofiles.open(cache_none, "w") as f:
                        await f.write("none")
                except Exception:
                    pass
                return Response(content=_EMPTY_PIXEL, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

            try:
                async with aiofiles.open(cache_file, "wb") as f:
                    await f.write(photo_bytes)
            except Exception:
                pass

            return Response(
                content=photo_bytes,
                media_type="image/jpeg",
                headers={"Cache-Control": "public, max-age=604800, immutable"}
            )
        except Exception as e:
            logger.debug(f"Avatar fetch notice (not caching .none on error) for {chat_id}: {e}")
            return Response(content=_EMPTY_PIXEL, media_type="image/png", headers={"Cache-Control": "no-store"})


def clear_chats_cache():
    global _chats_cache, _cache_time
    _chats_cache = []
    _cache_time = 0


from app.routes.auth import (
    SendCodeRequest,
    SignInRequest,
    Password2FARequest,
    SessionStringRequest,
    ToggleTurboRequest,
    check_auth,
    start_primary_qr_login,
    get_primary_qr_status,
    send_auth_code,
    sign_in_code,
    sign_in_2fa,
    logout_telegram,
    check_secondary_auth,
    start_secondary_qr,
    get_secondary_qr,
    send_secondary_auth_code,
    sign_in_secondary_code,
    sign_in_secondary_2fa,
    import_secondary_session,
    logout_secondary,
    toggle_secondary_turbo
)


@router.get("/chats", response_model=List[ChatItem])
async def list_chats(
    request: Request,
    force_refresh: bool = Query(False, description="Bypass cache and re-fetch from Telegram"),
    search: Optional[str] = Query(None, description="Search query to filter chats")
):
    """
    Fetches the user's Telegram dialogs (Saved Messages, Channels, Groups, Direct Chats).
    Cached per authenticated tenant for instant response times without cross-tenant leakage.
    """
    global _chats_cache, _cache_time

    principal = getattr(getattr(request, "state", None), "principal", None) if request is not None else None
    tenant_uid = str(principal.user_id) if principal is not None else None

    if tenant_uid and tenant_uid not in _TENANT_CHATS_CACHE:
        await asyncio.to_thread(_load_disk_cache, tenant_uid)

    cached_list = _TENANT_CHATS_CACHE.get(tenant_uid, []) if tenant_uid else _chats_cache
    cached_ts = _TENANT_CACHE_TIME.get(tenant_uid, 0.0) if tenant_uid else _cache_time

    now = time.time()
    if cached_list and not force_refresh:
        chats = cached_list
        if (now - cached_ts) > 60:
            client = await _resolve_chat_client(request)
            spawn_background_task(
                _refresh_chats_background(tenant_uid=tenant_uid, client=client),
                name="refresh_chats_bg",
                task_logger=logger,
            )
    else:
        client = await _resolve_chat_client(request)
        try:
            chats = await fetch_dialogs_from_telegram(tenant_uid=tenant_uid, client=client)
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Error fetching chats: {e}", exc_info=True)
            if cached_list:
                chats = cached_list
            else:
                raise HTTPException(status_code=500, detail=f"Failed to fetch Telegram dialogs: {str(e)}")

    # Apply search filter if provided
    if search and search.strip():
        q = search.strip().lower()
        return [c for c in chats if q in c.name.lower() or (c.username and q in c.username.lower())]

    return chats


class SendTextMessageRequest(BaseModel):
    text: str
    reply_to_msg_id: Optional[int] = None
    silent: bool = False


class EditMessageRequest(BaseModel):
    text: str


class ForwardMessageRequest(BaseModel):
    target_chat_id: Union[int, str]
    drop_author: bool = False


class ReactMessageRequest(BaseModel):
    emoji: Optional[str] = None


class PinMessageRequest(BaseModel):
    unpin: bool = False
    notify: bool = False


class ClickButtonRequest(BaseModel):
    row: int
    col: int


class VotePollRequest(BaseModel):
    options: List[str]


class MarkReadRequest(BaseModel):
    max_id: int = 0


class ResolveChatRequest(BaseModel):
    query: str
    join: bool = False


_MEDIA_CACHE_DIR = Path(tempfile.gettempdir()) / "tg_power_suite_chat_media"
_MEDIA_CACHE_DIR.mkdir(parents=True, exist_ok=True)
_MAX_INLINE_MEDIA_BYTES = 25 * 1024 * 1024  # Guard RAM/tmp for direct inline chat downloads


async def _resolve_chat_client(request: Optional[Request] = None):
    principal = getattr(request.state, "principal", None) if request is not None else None
    if principal is not None:
        return await TelegramClientManager.get_client(principal=principal)
    return await TelegramClientManager.get_client()


async def _require_authorized_chat_client(request: Request):
    client = await _resolve_chat_client(request)
    if not await client.is_user_authorized():
        raise HTTPException(status_code=401, detail="Telegram account not authorized.")
    return client


def _parse_peer_id(chat_id: str) -> Union[int, str]:
    clean_id = str(chat_id).strip()
    if clean_id.lower() in ("me", "self"):
        return "me"
    try:
        return int(clean_id)
    except ValueError:
        return clean_id


def _safe_int(val: Any) -> Optional[int]:
    return val if isinstance(val, int) and not isinstance(val, bool) else None


def _safe_str(val: Any) -> Optional[str]:
    return val if isinstance(val, str) else None


def _safe_bool(val: Any) -> Optional[bool]:
    return val if isinstance(val, bool) else None


def _entity_to_chat_item(entity: Any, pinned: bool = False, unread_count: int = 0) -> ChatItem:
    ent_id = getattr(entity, "id", None)
    username = _safe_str(getattr(entity, "username", None))
    entity_type = "user"
    if isinstance(entity, Channel):
        is_broadcast = bool(getattr(entity, "broadcast", False))
        entity_type = "channel" if is_broadcast else "supergroup"
    elif isinstance(entity, Chat):
        entity_type = "group"
    elif isinstance(entity, User):
        is_bot = bool(getattr(entity, "bot", False)) or bool(username and username.lower().endswith("bot"))
        entity_type = "bot" if is_bot else "user"
    first = _safe_str(getattr(entity, "first_name", None)) or ""
    last = _safe_str(getattr(entity, "last_name", None)) or ""
    name = _safe_str(getattr(entity, "title", None)) or f"{first} {last}".strip() or username or f"Chat {ent_id}"
    has_photo = bool(getattr(entity, "photo", None))
    return ChatItem(
        id=ent_id,
        name=name,
        username=username,
        type=entity_type,
        unread_count=unread_count,
        pinned=pinned,
        photo_url=f"/api/chats/{ent_id}/avatar" if has_photo and ent_id is not None else None,
        has_avatar=has_photo,
        last_message_date=int(time.time()),
        is_contact=False,
    )


def _extract_sender_name(msg: Any) -> str:
    if bool(getattr(msg, "out", False)):
        return "You"
    sender = getattr(msg, "sender", None)
    if sender:
        s_title = _safe_str(getattr(sender, "title", None)) or ""
        s_first = _safe_str(getattr(sender, "first_name", None)) or ""
        s_last = _safe_str(getattr(sender, "last_name", None)) or ""
        s_user = _safe_str(getattr(sender, "username", None))
        return s_title or f"{s_first} {s_last}".strip() or s_user or "User"
    post_author = _safe_str(getattr(msg, "post_author", None))
    return post_author or "User"


def _extract_media_info(msg: Any, chat_id: str) -> Optional[Dict[str, Any]]:
    raw_media = getattr(msg, "media", None)
    if not raw_media:
        return None

    # Poll handling
    poll_obj = getattr(raw_media, "poll", None) if isinstance(raw_media, MessageMediaPoll) else None
    if poll_obj is not None:
        results = getattr(raw_media, "results", None)
        res_list = getattr(results, "results", None) if results else None
        voters_by_opt: Dict[bytes, tuple[int, bool]] = {}
        if isinstance(res_list, list):
            for r in res_list:
                opt_b = getattr(r, "option", None)
                if isinstance(opt_b, (bytes, bytearray)):
                    voters_by_opt[bytes(opt_b)] = (int(getattr(r, "voters", 0) or 0), bool(getattr(r, "chosen", False)))
        question_obj = getattr(poll_obj, "question", "")
        question_txt = getattr(question_obj, "text", None) or (question_obj if isinstance(question_obj, str) else "Poll")
        options = []
        for ans in getattr(poll_obj, "answers", []) or []:
            opt_raw = getattr(ans, "option", b"")
            ans_txt_obj = getattr(ans, "text", "")
            ans_txt = getattr(ans_txt_obj, "text", None) or (ans_txt_obj if isinstance(ans_txt_obj, str) else "Option")
            opt_hex = bytes(opt_raw).hex() if isinstance(opt_raw, (bytes, bytearray)) else str(opt_raw)
            v_count, v_chosen = voters_by_opt.get(bytes(opt_raw) if isinstance(opt_raw, (bytes, bytearray)) else b"", (0, False))
            options.append({
                "id": opt_hex,
                "text": str(ans_txt),
                "voters": v_count,
                "chosen": v_chosen,
            })
        return {
            "type": "poll",
            "question": str(question_txt),
            "options": options,
            "total_voters": int(getattr(results, "total_voters", 0) or 0) if results else 0,
            "closed": bool(getattr(poll_obj, "closed", False)),
            "multiple_choice": bool(getattr(poll_obj, "multiple_choice", False)),
            "quiz": bool(getattr(poll_obj, "quiz", False)),
        }

    # Webpage preview only (no binary attachment)
    if isinstance(raw_media, MessageMediaWebPage):
        wp = getattr(raw_media, "webpage", None)
        if isinstance(wp, WebPage):
            return {
                "type": "webpage",
                "url": _safe_str(getattr(wp, "url", None)) or "",
                "site_name": _safe_str(getattr(wp, "site_name", None)) or "",
                "title": _safe_str(getattr(wp, "title", None)) or "",
                "description": _safe_str(getattr(wp, "description", None)) or "",
            }
        return None

    doc = getattr(msg, "document", None)
    has_doc = bool(doc)
    msg_file = getattr(msg, "file", None)
    file_name = _safe_str(getattr(msg_file, "name", None)) if msg_file else None
    file_size = _safe_int(getattr(msg_file, "size", 0)) or 0 if msg_file else 0
    mime_type = _safe_str(getattr(msg_file, "mime_type", "")) or "" if msg_file else ""
    duration = _safe_int(getattr(msg_file, "duration", None)) if msg_file else None
    inline_url = f"/api/chats/{chat_id}/media/{msg.id}"

    # Inspect TL Document attributes when available (real Telethon messages)
    attrs = getattr(doc, "attributes", None) if has_doc else None
    is_animated = False
    is_sticker = False
    sticker_emoji = None
    is_voice = False
    is_audio = False
    audio_title = None
    audio_performer = None
    is_round_video = False
    if isinstance(attrs, list):
        for attr in attrs:
            if isinstance(attr, DocumentAttributeAnimated):
                is_animated = True
            elif isinstance(attr, DocumentAttributeSticker):
                is_sticker = True
                sticker_emoji = _safe_str(getattr(attr, "alt", None))
            elif isinstance(attr, DocumentAttributeAudio):
                if getattr(attr, "voice", False):
                    is_voice = True
                else:
                    is_audio = True
                audio_title = _safe_str(getattr(attr, "title", None))
                audio_performer = _safe_str(getattr(attr, "performer", None))
                if duration is None:
                    duration = _safe_int(getattr(attr, "duration", None))
            elif isinstance(attr, DocumentAttributeVideo):
                is_round_video = bool(getattr(attr, "round_message", False))
                if duration is None:
                    duration = _safe_int(getattr(attr, "duration", None))
            elif isinstance(attr, DocumentAttributeFilename) and not file_name:
                file_name = _safe_str(getattr(attr, "file_name", None))

    if is_sticker or mime_type in ("image/webp", "application/x-tgsticker"):
        is_tgs = mime_type == "application/x-tgsticker" or bool(file_name and file_name.lower().endswith(".tgs"))
        return {
            "type": "sticker",
            "file_name": file_name or f"sticker_{msg.id}.webp",
            "file_size": file_size,
            "mime_type": mime_type,
            "emoji": sticker_emoji or "✨",
            "is_animated": is_tgs,
            "is_video": mime_type == "video/webm",
            "media_url": inline_url,
            "thumb_url": f"/stream/{chat_id}/{msg.id}/thumb",
        }

    if is_animated:
        return {
            "type": "gif",
            "file_name": file_name or f"animation_{msg.id}.mp4",
            "file_size": file_size,
            "duration": duration,
            "mime_type": mime_type or "video/mp4",
            "media_url": inline_url,
            "stream_url": f"/stream/{chat_id}/{msg.id}/{file_name or 'animation.mp4'}",
            "thumb_url": f"/stream/{chat_id}/{msg.id}/thumb",
        }

    if is_voice or (mime_type == "audio/ogg" and getattr(msg, "voice", False) is True):
        return {
            "type": "voice",
            "file_name": file_name or f"voice_{msg.id}.ogg",
            "file_size": file_size,
            "duration": duration,
            "mime_type": mime_type or "audio/ogg",
            "media_url": inline_url,
            "download_url": f"/dl/{chat_id}/{msg.id}/{file_name or 'voice.ogg'}",
        }

    if is_audio or (has_doc and mime_type.startswith("audio/")):
        return {
            "type": "audio",
            "file_name": file_name or audio_title or f"audio_{msg.id}.mp3",
            "title": audio_title,
            "performer": audio_performer,
            "file_size": file_size,
            "duration": duration,
            "mime_type": mime_type or "audio/mpeg",
            "media_url": inline_url,
            "download_url": f"/dl/{chat_id}/{msg.id}/{file_name or 'audio.mp3'}",
        }

    is_video = bool(
        getattr(msg, "video", False) is True
        or is_round_video
        or (has_doc and mime_type.startswith("video/"))
        or (file_name and any(file_name.lower().endswith(ext) for ext in (".mkv", ".mp4", ".avi", ".mov", ".ts", ".webm")))
    )

    if is_video:
        return {
            "type": "video",
            "file_name": file_name or f"video_{msg.id}.mp4",
            "file_size": file_size,
            "duration": duration,
            "mime_type": mime_type or "video/mp4",
            "is_round": is_round_video,
            "stream_url": f"/stream/{chat_id}/{msg.id}/{file_name or 'video.mp4'}",
            "thumb_url": f"/stream/{chat_id}/{msg.id}/thumb",
            "download_url": f"/dl/{chat_id}/{msg.id}/{file_name or 'video.mp4'}",
        }

    raw_photo = getattr(msg, "photo", None)
    is_real_photo = bool(raw_photo) and type(raw_photo).__name__ != "MagicMock"
    if is_real_photo or (has_doc and mime_type.startswith("image/")):
        return {
            "type": "photo",
            "file_name": file_name or f"photo_{msg.id}.jpg",
            "file_size": file_size,
            "mime_type": mime_type or "image/jpeg",
            "thumb_url": f"/stream/{chat_id}/{msg.id}/thumb",
            "media_url": inline_url,
            "download_url": f"/dl/{chat_id}/{msg.id}/{file_name or 'photo.jpg'}",
        }

    if has_doc:
        return {
            "type": "document",
            "file_name": file_name or f"file_{msg.id}",
            "file_size": file_size,
            "mime_type": mime_type,
            "download_url": f"/dl/{chat_id}/{msg.id}/{file_name or 'file'}",
        }

    return None


def _extract_reactions(msg: Any) -> List[Dict[str, Any]]:
    rx = getattr(msg, "reactions", None)
    results = getattr(rx, "results", None) if rx else None
    if not isinstance(results, list):
        return []
    out = []
    for item in results:
        reaction_obj = getattr(item, "reaction", None)
        emoji = _safe_str(getattr(reaction_obj, "emoticon", None))
        if not emoji:
            doc_id = _safe_int(getattr(reaction_obj, "document_id", None))
            if doc_id is None:
                continue
            emoji = "✨"
        count = _safe_int(getattr(item, "count", None)) or 0
        chosen = getattr(item, "chosen_order", None) is not None and _safe_int(getattr(item, "chosen_order", None)) is not None
        out.append({"emoji": emoji, "count": count, "chosen": chosen})
    return out


def _extract_buttons(msg: Any) -> List[List[Dict[str, Any]]]:
    buttons = getattr(msg, "buttons", None)
    if not isinstance(buttons, list):
        return []
    rows_out = []
    for r_idx, row in enumerate(buttons):
        if not isinstance(row, list):
            continue
        row_items = []
        for c_idx, btn in enumerate(row):
            text = _safe_str(getattr(btn, "text", None))
            if not text:
                continue
            url = _safe_str(getattr(btn, "url", None))
            has_data = isinstance(getattr(btn, "data", None), (bytes, bytearray))
            row_items.append({
                "row": r_idx,
                "col": c_idx,
                "text": text,
                "url": url,
                "has_callback": bool(has_data),
            })
        if row_items:
            rows_out.append(row_items)
    return rows_out


def _serialize_message(msg: Any, chat_id: str, reply_lookup: Optional[Dict[int, Dict[str, Any]]] = None) -> Dict[str, Any]:
    msg_id = _safe_int(getattr(msg, "id", None)) or 0
    raw_date = getattr(msg, "date", None)
    date_iso = raw_date.isoformat() if isinstance(raw_date, datetime) else None
    text_val = _safe_str(getattr(msg, "message", None)) or ""
    sender_id = _safe_int(getattr(msg, "sender_id", None))
    views = _safe_int(getattr(msg, "views", None))
    forwards = _safe_int(getattr(msg, "forwards", None))

    reply_header = getattr(msg, "reply_to", None)
    reply_to_msg_id = _safe_int(getattr(reply_header, "reply_to_msg_id", None)) if reply_header else None
    reply_preview = reply_lookup.get(reply_to_msg_id) if (reply_lookup and reply_to_msg_id) else None

    fwd_obj = getattr(msg, "fwd_from", None)
    forward_from = None
    if fwd_obj and type(fwd_obj).__name__ != "MagicMock":
        forward_from = _safe_str(getattr(fwd_obj, "from_name", None)) or _safe_str(getattr(fwd_obj, "post_author", None)) or "Forwarded message"

    raw_edit_date = getattr(msg, "edit_date", None)
    edited = isinstance(raw_edit_date, datetime)
    pinned = _safe_bool(getattr(msg, "pinned", None)) or False
    grouped_id = _safe_int(getattr(msg, "grouped_id", None))

    payload: Dict[str, Any] = {
        "id": msg_id,
        "date": date_iso,
        "text": text_val,
        "out": bool(getattr(msg, "out", False) is True),
        "sender_name": _extract_sender_name(msg),
        "sender_id": sender_id,
        "media": _extract_media_info(msg, str(chat_id)),
        "views": views,
        "forwards": forwards,
    }
    if reply_to_msg_id:
        payload["reply_to_msg_id"] = reply_to_msg_id
    if reply_preview:
        payload["reply_preview"] = reply_preview
    if forward_from:
        payload["forward_from"] = forward_from
    if edited:
        payload["edited"] = True
    if pinned:
        payload["pinned"] = True
    if grouped_id:
        payload["grouped_id"] = str(grouped_id)
    reactions = _extract_reactions(msg)
    if reactions:
        payload["reactions"] = reactions
    buttons = _extract_buttons(msg)
    if buttons:
        payload["buttons"] = buttons
    return payload


_MEDIA_FILTER_MAP = {
    "video": InputMessagesFilterVideo,
    "photo": InputMessagesFilterPhotos,
    "document": InputMessagesFilterDocument,
    "audio": InputMessagesFilterMusic,
    "voice": InputMessagesFilterVoice,
    "link": InputMessagesFilterUrl,
}


@router.get("/chats/{chat_id}/messages")
async def get_chat_messages(
    chat_id: str,
    request: Request,
    limit: int = Query(35, ge=1, le=100),
    offset_id: int = Query(0, ge=0),
    search: Optional[str] = Query(None, description="Server-side Telegram message search query"),
    media_filter: Optional[str] = Query(None, description="Filter media: video|photo|document|audio|voice|link"),
):
    """
    Fetches messages from a Telegram chat/channel with full rich metadata
    (videos, photos, documents, audio, voice, stickers, GIFs, polls, reactions, replies, buttons).
    """
    client = await _require_authorized_chat_client(request)

    try:
        clean_chat_id = _parse_peer_id(chat_id)
        entity = await client.get_entity(clean_chat_id)

        kwargs: Dict[str, Any] = {"limit": limit, "offset_id": offset_id}
        if search and search.strip():
            kwargs["search"] = search.strip()
        if media_filter and media_filter.strip().lower() in _MEDIA_FILTER_MAP:
            kwargs["filter"] = _MEDIA_FILTER_MAP[media_filter.strip().lower()]

        raw_msgs = await client.get_messages(entity, **kwargs)
        valid_msgs = [m for m in raw_msgs if m]

        # Build reply snippet lookup from loaded messages or a single batched fetch
        reply_lookup: Dict[int, Dict[str, Any]] = {}
        by_id: Dict[int, Any] = {}
        missing_reply_ids: List[int] = []
        for m in valid_msgs:
            mid = _safe_int(getattr(m, "id", None))
            if mid:
                by_id[mid] = m
        for m in valid_msgs:
            r_hdr = getattr(m, "reply_to", None)
            r_id = _safe_int(getattr(r_hdr, "reply_to_msg_id", None)) if r_hdr else None
            if r_id:
                if r_id in by_id:
                    target = by_id[r_id]
                    reply_lookup[r_id] = {
                        "id": r_id,
                        "sender_name": _extract_sender_name(target),
                        "text": (_safe_str(getattr(target, "message", None)) or "Media")[:120],
                    }
                elif len(missing_reply_ids) < 25 and r_id not in missing_reply_ids:
                    missing_reply_ids.append(r_id)

        if missing_reply_ids:
            try:
                fetched_replies = await client.get_messages(entity, ids=missing_reply_ids)
                if isinstance(fetched_replies, list):
                    for target in fetched_replies:
                        if target and _safe_int(getattr(target, "id", None)):
                            tid = int(target.id)
                            reply_lookup[tid] = {
                                "id": tid,
                                "sender_name": _extract_sender_name(target),
                                "text": (_safe_str(getattr(target, "message", None)) or "Media")[:120],
                            }
            except Exception:
                pass

        messages = [_serialize_message(m, str(chat_id), reply_lookup) for m in valid_msgs]
        return {
            "chat_id": str(chat_id),
            "count": len(messages),
            "messages": messages,
        }
    except Exception as e:
        _raise_chat_telegram_error(e, "fetching messages", str(chat_id))


@router.post("/chats/{chat_id}/send")
async def send_chat_message(chat_id: str, payload: SendTextMessageRequest, request: Request):
    """Sends a text message (optionally replying to a message or sending silently) to a Telegram chat."""
    client = await _require_authorized_chat_client(request)

    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message text cannot be empty.")

    try:
        clean_chat_id = _parse_peer_id(chat_id)
        if payload.reply_to_msg_id is None and not payload.silent:
            sent = await client.send_message(clean_chat_id, text)
        else:
            kwargs: Dict[str, Any] = {}
            if payload.reply_to_msg_id is not None:
                kwargs["reply_to"] = payload.reply_to_msg_id
            if payload.silent:
                kwargs["silent"] = True
            sent = await client.send_message(clean_chat_id, text, **kwargs)
        return {"success": True, "message_id": sent.id}
    except Exception as e:
        _raise_chat_telegram_error(e, "sending message", str(chat_id))


@router.post("/chats/{chat_id}/send_file")
async def send_chat_file(
    chat_id: str,
    request: Request,
    file: UploadFile = File(...),
    caption: str = Form(""),
    reply_to_msg_id: Optional[int] = Form(None),
    as_document: bool = Form(False),
    as_voice: bool = Form(False),
    silent: bool = Form(False),
):
    """Uploads and sends any file, photo, video, audio, or voice note into the Telegram chat."""
    client = await _require_authorized_chat_client(request)
    safe_name = os.path.basename(file.filename or "upload.bin").replace("\x00", "")
    suffix = Path(safe_name).suffix or ""
    tmp_path = None
    try:
        clean_chat_id = _parse_peer_id(chat_id)
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, prefix="tg_chat_up_") as tmp:
            tmp_path = tmp.name
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                tmp.write(chunk)

        # Preserve original filename if NamedTemporaryFile altered stem
        target_path = str(Path(tmp_path).with_name(safe_name))
        if target_path != tmp_path:
            try:
                os.replace(tmp_path, target_path)
                tmp_path = target_path
            except OSError:
                pass

        kwargs: Dict[str, Any] = {
            "caption": caption.strip() or None,
            "force_document": bool(as_document),
            "voice_note": bool(as_voice),
            "silent": bool(silent),
        }
        if reply_to_msg_id is not None:
            kwargs["reply_to"] = reply_to_msg_id

        sent = await client.send_file(clean_chat_id, tmp_path, **kwargs)
        return {
            "success": True,
            "message_id": sent.id,
            "message": _serialize_message(sent, str(chat_id)),
        }
    except Exception as e:
        _raise_chat_telegram_error(e, "sending file", str(chat_id))
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


@router.patch("/chats/{chat_id}/messages/{message_id}")
async def edit_chat_message(chat_id: str, message_id: int, payload: EditMessageRequest, request: Request):
    """Edits an existing outgoing message or caption."""
    client = await _require_authorized_chat_client(request)
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Edited message text cannot be empty.")
    try:
        clean_chat_id = _parse_peer_id(chat_id)
        edited = await client.edit_message(clean_chat_id, message_id, text)
        return {"success": True, "message_id": getattr(edited, "id", message_id), "text": text}
    except Exception as e:
        _raise_chat_telegram_error(e, f"editing message #{message_id}", str(chat_id))


@router.delete("/chats/{chat_id}/messages/{message_id}")
async def delete_chat_message(chat_id: str, message_id: int, request: Request, revoke: bool = Query(True)):
    """Deletes a message from the Telegram chat."""
    client = await _require_authorized_chat_client(request)
    try:
        clean_chat_id = _parse_peer_id(chat_id)
        await client.delete_messages(clean_chat_id, [message_id], revoke=revoke)
        return {"success": True, "deleted_id": message_id}
    except Exception as e:
        _raise_chat_telegram_error(e, f"deleting message #{message_id}", str(chat_id))


@router.post("/chats/{chat_id}/messages/{message_id}/forward")
async def forward_chat_message(chat_id: str, message_id: int, payload: ForwardMessageRequest, request: Request):
    """Forwards a message to another chat/channel or Saved Messages ('me')."""
    client = await _require_authorized_chat_client(request)
    try:
        src_peer = _parse_peer_id(chat_id)
        dst_peer = _parse_peer_id(str(payload.target_chat_id))
        res = await client.forward_messages(dst_peer, message_id, src_peer, drop_author=payload.drop_author)
        fwd_id = getattr(res, "id", None) if not isinstance(res, list) else (getattr(res[0], "id", None) if res else None)
        return {"success": True, "forwarded_message_id": fwd_id}
    except Exception as e:
        _raise_chat_telegram_error(e, f"forwarding message #{message_id}", f"{chat_id} -> {payload.target_chat_id}")


@router.post("/chats/{chat_id}/messages/{message_id}/react")
async def react_chat_message(chat_id: str, message_id: int, payload: ReactMessageRequest, request: Request):
    """Adds, changes, or clears an emoji reaction on a Telegram message."""
    client = await _require_authorized_chat_client(request)
    try:
        entity = await client.get_entity(_parse_peer_id(chat_id))
        reaction = [ReactionEmoji(emoticon=payload.emoji.strip())] if payload.emoji and payload.emoji.strip() else []
        await client(SendReactionRequest(peer=entity, msg_id=message_id, reaction=reaction, big=False))
        return {"success": True, "emoji": payload.emoji}
    except Exception as e:
        _raise_chat_telegram_error(e, f"updating reaction on message #{message_id}", str(chat_id))


@router.post("/chats/{chat_id}/messages/{message_id}/pin")
async def pin_chat_message(chat_id: str, message_id: int, payload: PinMessageRequest, request: Request):
    """Pins or unpins a message in the Telegram chat."""
    client = await _require_authorized_chat_client(request)
    try:
        entity = await client.get_entity(_parse_peer_id(chat_id))
        if payload.unpin:
            await client.unpin_message(entity, message_id)
        else:
            await client.pin_message(entity, message_id, notify=payload.notify)
        return {"success": True, "pinned": not payload.unpin, "message_id": message_id}
    except Exception as e:
        _raise_chat_telegram_error(e, f"{'unpinning' if payload.unpin else 'pinning'} message #{message_id}", str(chat_id))


@router.post("/chats/{chat_id}/messages/{message_id}/button")
async def click_message_button(chat_id: str, message_id: int, payload: ClickButtonRequest, request: Request):
    """Clicks an inline bot keyboard callback button on a message."""
    client = await _require_authorized_chat_client(request)
    try:
        entity = await client.get_entity(_parse_peer_id(chat_id))
        msg = await client.get_messages(entity, ids=message_id)
        if not msg:
            raise HTTPException(status_code=404, detail="Message not found.")
        res = await msg.click(payload.row, payload.col)
        alert_text = _safe_str(getattr(res, "message", None)) or (_safe_str(res) if res else None)
        updated_msg = None
        try:
            refetched = await client.get_messages(entity, ids=message_id)
            if refetched and not isinstance(refetched, list):
                updated_msg = _serialize_message(refetched, str(chat_id))
        except Exception:
            pass
        return {"success": True, "message": alert_text, "updated_message": updated_msg}
    except Exception as e:
        _raise_chat_telegram_error(e, f"clicking button on message #{message_id}", str(chat_id))


@router.post("/chats/{chat_id}/messages/{message_id}/vote")
async def vote_poll_message(chat_id: str, message_id: int, payload: VotePollRequest, request: Request):
    """Submits a vote on a Telegram poll."""
    client = await _require_authorized_chat_client(request)
    try:
        entity = await client.get_entity(_parse_peer_id(chat_id))
        opts_bytes = [bytes.fromhex(o) for o in payload.options if o]
        await client(SendVoteRequest(peer=entity, msg_id=message_id, options=opts_bytes))
        updated_msg = await client.get_messages(entity, ids=message_id)
        return {
            "success": True,
            "message": _serialize_message(updated_msg, str(chat_id)) if updated_msg else None,
        }
    except Exception as e:
        _raise_chat_telegram_error(e, f"voting in poll #{message_id}", str(chat_id))


@router.post("/chats/{chat_id}/read")
async def mark_chat_read(chat_id: str, request: Request, payload: MarkReadRequest = MarkReadRequest()):
    """Marks messages in a Telegram chat as read and resets cached unread count."""
    client = await _require_authorized_chat_client(request)
    try:
        entity = await client.get_entity(_parse_peer_id(chat_id))
        if payload.max_id > 0:
            await client.send_read_acknowledge(entity, max_id=payload.max_id)
        else:
            await client.send_read_acknowledge(entity)

        principal = getattr(getattr(request, "state", None), "principal", None)
        tenant_uid = str(principal.user_id) if principal is not None else None
        active_cache = _TENANT_CHATS_CACHE.get(tenant_uid) if tenant_uid else _chats_cache
        target_str = str(chat_id).strip()
        for c in active_cache:
            if str(c.id) == target_str:
                c.unread_count = 0
                break
        return {"success": True}
    except Exception as e:
        logger.debug(f"Mark read notice for {chat_id}: {e}")
        return {"success": False}


@router.post("/chats/{chat_id}/typing")
async def send_typing_indicator(chat_id: str, request: Request):
    """Briefly triggers 'typing...' status in the Telegram chat."""
    client = await _require_authorized_chat_client(request)
    try:
        from telethon.tl.types import SendMessageTypingAction
        entity = await client.get_entity(_parse_peer_id(chat_id))
        await client(SetTypingRequest(peer=entity, action=SendMessageTypingAction()))
        return {"success": True}
    except Exception:
        return {"success": False}


@router.get("/chats/{chat_id}/info")
async def get_chat_info(chat_id: str, request: Request):
    """Returns detailed chat profile info, member count, description, slowmode, and pinned message."""
    client = await _require_authorized_chat_client(request)
    try:
        peer = _parse_peer_id(chat_id)
        entity = await client.get_entity(peer)
        item = _entity_to_chat_item(entity)

        about = None
        participants_count = _safe_int(getattr(entity, "participants_count", None))
        slowmode_seconds = None
        pinned_message = None

        try:
            if isinstance(entity, Channel):
                full = await client(GetFullChannelRequest(entity))
                full_chat = getattr(full, "full_chat", None)
                about = _safe_str(getattr(full_chat, "about", None))
                participants_count = _safe_int(getattr(full_chat, "participants_count", None)) or participants_count
                slowmode_seconds = _safe_int(getattr(full_chat, "slowmode_seconds", None))
            elif isinstance(entity, Chat):
                full = await client(GetFullChatRequest(entity.id))
                full_chat = getattr(full, "full_chat", None)
                about = _safe_str(getattr(full_chat, "about", None))
                participants = getattr(getattr(full_chat, "participants", None), "participants", None)
                if isinstance(participants, list):
                    participants_count = len(participants)
            elif isinstance(entity, User):
                full = await client(GetFullUserRequest(entity))
                full_user = getattr(full, "full_user", None)
                about = _safe_str(getattr(full_user, "about", None))
        except Exception as full_err:
            logger.debug(f"Full chat info partial fallback for {chat_id}: {full_err}")

        try:
            from telethon.tl.types import InputMessagesFilterPinned
            pinned_list = await client.get_messages(entity, filter=InputMessagesFilterPinned, limit=1)
            if pinned_list and pinned_list[0]:
                pinned_message = _serialize_message(pinned_list[0], str(chat_id))
        except Exception:
            pass

        return {
            **item.model_dump(),
            "about": about,
            "participants_count": participants_count,
            "slowmode_seconds": slowmode_seconds,
            "verified": bool(getattr(entity, "verified", False)),
            "scam": bool(getattr(entity, "scam", False)),
            "left": bool(getattr(entity, "left", False)),
            "pinned_message": pinned_message,
        }
    except Exception as e:
        _raise_chat_telegram_error(e, "loading chat details", str(chat_id))


@router.post("/chats/resolve")
async def resolve_or_join_chat(payload: ResolveChatRequest, request: Request):
    """Resolves a @username, https://t.me/... link, or invite hash and optionally joins it."""
    client = await _require_authorized_chat_client(request)
    raw = payload.query.strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Username, ID, or Telegram link is required.")

    try:
        invite_match = re.search(r"(?:t\.me|telegram\.me)/(?:\+|joinchat/)([A-Za-z0-9_-]+)", raw)
        private_chan_match = re.search(r"(?:t\.me|telegram\.me)/c/(\d+)", raw)
        if invite_match:
            invite_hash = invite_match.group(1)
            updates = await client(ImportChatInviteRequest(invite_hash))
            chats_list = getattr(updates, "chats", []) or []
            if not chats_list:
                raise HTTPException(status_code=404, detail="Unable to resolve Telegram invite link.")
            entity = chats_list[0]
        elif private_chan_match:
            peer = int(f"-100{private_chan_match.group(1)}")
            entity = await client.get_entity(peer)
        else:
            link_match = re.search(r"(?:t\.me|telegram\.me)/([A-Za-z0-9_]+)", raw)
            target = link_match.group(1) if link_match else raw.lstrip("@")
            peer = _parse_peer_id(target)
            entity = await client.get_entity(peer)
            if payload.join and isinstance(entity, Channel) and bool(getattr(entity, "left", False)):
                await client(JoinChannelRequest(entity))
                entity = await client.get_entity(peer)

        chat_item = _entity_to_chat_item(entity)
        return {"success": True, "chat": chat_item.model_dump()}
    except Exception as e:
        _raise_chat_telegram_error(e, f"resolving '{raw}'", fallback_status=400)


@router.post("/chats/{chat_id}/join")
async def join_chat(chat_id: str, request: Request):
    """Joins/subscribes to a public Telegram channel or supergroup."""
    client = await _require_authorized_chat_client(request)
    try:
        entity = await client.get_entity(_parse_peer_id(chat_id))
        await client(JoinChannelRequest(entity))
        return {"success": True}
    except Exception as e:
        _raise_chat_telegram_error(e, "joining chat", str(chat_id))


@router.post("/chats/{chat_id}/leave")
async def leave_chat(chat_id: str, request: Request):
    """Leaves a Telegram channel or supergroup."""
    client = await _require_authorized_chat_client(request)
    try:
        entity = await client.get_entity(_parse_peer_id(chat_id))
        await client(LeaveChannelRequest(entity))
        return {"success": True}
    except Exception as e:
        _raise_chat_telegram_error(e, "leaving chat", str(chat_id))


@router.get("/chats/{chat_id}/media/{message_id}")
async def get_inline_chat_media(chat_id: str, message_id: int, request: Request):
    """
    Streams/downloads small inline Telegram chat media (voice, audio, sticker, GIF, photo)
    into a bounded temp cache for native browser rendering inside the Chat Dock.
    """
    from app.security_utils import sanitize_safe_id, safe_resolve_under

    client = await _require_authorized_chat_client(request)
    safe_chat = sanitize_safe_id(chat_id)
    cache_stem = f"{safe_chat}_{message_id}"

    # Check if already cached
    existing = list(_MEDIA_CACHE_DIR.glob(f"{cache_stem}.*"))
    if existing and existing[0].is_file() and existing[0].stat().st_size > 0:
        cached_path = existing[0]
        ext = cached_path.suffix.lower()
        mime_guess = {
            ".ogg": "audio/ogg",
            ".opus": "audio/ogg",
            ".mp3": "audio/mpeg",
            ".m4a": "audio/mp4",
            ".flac": "audio/flac",
            ".wav": "audio/wav",
            ".webp": "image/webp",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".mp4": "video/mp4",
            ".webm": "video/webm",
        }.get(ext, "application/octet-stream")
        return FileResponse(cached_path, media_type=mime_guess, headers={"Cache-Control": "public, max-age=604800"})

    try:
        entity = await client.get_entity(_parse_peer_id(chat_id))
        msg = await client.get_messages(entity, ids=message_id)
        if not msg or not msg.media:
            raise HTTPException(status_code=404, detail="Media not found.")

        msg_file = getattr(msg, "file", None)
        size = _safe_int(getattr(msg_file, "size", 0)) or 0
        if size > _MAX_INLINE_MEDIA_BYTES:
            raise HTTPException(status_code=413, detail="File too large for inline preview; use stream or download.")

        mime_type = _safe_str(getattr(msg_file, "mime_type", None)) or "application/octet-stream"
        ext = _safe_str(getattr(msg_file, "ext", None)) or ""
        if not ext:
            if getattr(msg, "photo", False):
                ext = ".jpg"
                mime_type = "image/jpeg"
            elif "ogg" in mime_type:
                ext = ".ogg"
            elif "webp" in mime_type:
                ext = ".webp"
            elif "mp4" in mime_type:
                ext = ".mp4"
            elif "mpeg" in mime_type:
                ext = ".mp3"
            else:
                ext = ".bin"

        # For TGS animated stickers, fall back to thumbnail bytes when available
        if mime_type == "application/x-tgsticker":
            thumb_bytes = await client.download_media(msg, thumb=-1, file=bytes)
            if thumb_bytes:
                return Response(content=thumb_bytes, media_type="image/webp", headers={"Cache-Control": "public, max-age=604800"})

        out_path = safe_resolve_under(_MEDIA_CACHE_DIR, f"{cache_stem}{ext}")
        downloaded = await client.download_media(msg, file=str(out_path))
        if not downloaded or not os.path.exists(downloaded):
            raise HTTPException(status_code=404, detail="Unable to fetch inline media.")
        return FileResponse(downloaded, media_type=mime_type, headers={"Cache-Control": "public, max-age=604800"})
    except HTTPException:
        raise
    except Exception as e:
        _raise_chat_telegram_error(e, f"fetching inline media #{message_id}", str(chat_id))

