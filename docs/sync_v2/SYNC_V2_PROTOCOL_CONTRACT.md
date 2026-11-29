# Sync & Messaging v2 — Protocol & API Contract

All Sync v2 realtime frames include explicit protocol versioning (`"version": 2`), canonical peer identity (`"canonical_peer_id"`), unique deduplication identifier (`"event_id"`), and revision/sequence ordering (`"rev"`, `"seq"`).

## 1. Socket.IO Event Contracts ([socket_handlers.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/socket_handlers.py), [telegram_sync.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/telegram_sync.py))

All server-emitted events are routed strictly to server-verified rooms (`user_<uuid>` or `legacy_admin` when single-tenant), never client-supplied room names.

### Server -> Client Control Events

| Event | Trigger | Payload Schema |
| --- | --- | --- |
| `sync:hello` | Initial Socket.IO connect | `{ "version": 2, "room": "user_<uuid>\|legacy_admin", "tenant_id": "<uuid>\|default" }` |
| `sync:replay_batch` | Response to `sync_resume` | `{ "version": 2, "reconcile_required": bool, "reason"?: "cursor_expired"\|"cursor_ahead_of_server"\|"unauthorized", "purged_before_seq": int, "latest_seq": int, "has_more"?: bool, "tenant_id": str, "account_id": str, "events": [SyncEvent...] }` |
| `sync:recovery_completed` | `on_network_restored()` single-flight `catch_up()` complete | `{ "version": 2, "tenant_id": str, "account_id": str, "reason": "network_restored", "ts": float }` |

### Client -> Server Control Event

- **`sync_resume`**: `{ "since_seq": int, "account_id"?: str }`
  - Any spoofed `tenant_id`, `user_id`, or `room` supplied by the client is ignored. The server derives `tenant_id` solely from the authenticated Socket.IO session (`_get_authorized_socket_session(sid)`).

### Server -> Client Versioned Domain Events

Every domain event carries the common envelope:
```json
{
  "version": 2,
  "event_id": "<unique-deterministic-id>",
  "seq": 104,
  "rev": 19,
  "tenant_id": "default",
  "account_id": "6161427514",
  "canonical_peer_id": "-1002372906767",
  "ts": 1764440000.123
}
```

1. **`chat:message_new`**: Adds `"chat_id"`, `"aliases"`, `"is_outgoing"`, and serialized `"message"` (`id`, `sender_id`, `sender_name`, `text`, `date`, `out`, `edited`, `reply_to_msg_id`, `media_type`, etc.). On local HTTP send (`POST /api/chats/{chat_id}/send`), the live MTProto echo is suppressed via dedup while `client_nonce` reconciles the optimistic placeholder cleanly on the frontend.
2. **`chat:message_edited`**: Adds `"chat_id"`, `"aliases"`, and updated serialized `"message"` (`edited: true`). Never increments unread counters.
3. **`chat:message_deleted`**: Adds `"chat_id"`, `"aliases"`, `"deleted_ids": number[]`, and `"attributed": bool`. Attributed cleanly even when `UpdateDeleteMessages` lacks `chat_id` via `sync_msg_peer_index`.
4. **`chat:read_updated`**: Adds `"chat_id"`, `"aliases"`, `"direction": "inbox"|"outbox"`, `"max_id": int`, `"unread_count": int`.
5. **`chats:dialog_delta`**: Replaces hot-path full dialog list broadcasts (`chats:dialog_updated` removed from message/read paths; kept only for explicit background full refresh `_refresh_chats_background`). Carries `"chat_id"`, `"aliases"`, `"unread_delta": int`, and compact `"delta"` (`id`, `canonical_peer_id`, `name`, `type`, `pinned`, `unread_count`, `unread_delta`, `last_message_date`, `last_message`).
6. **`cinema:videos_updated`**: Emitted asynchronously by isolated `CinemaCatalog` task with `"version": 2`, `"action": "incremental_add"|"incremental_delete"|"sync_refresh"`, `"chat_id"`, `"canonical_peer_id"`, `"canonical_chat_id"`, `"account_id"`, `"tenant_id"`, `"chat_ids"`, `"count"`, `"videos"`.

---

## 2. HTTP API Contracts ([chats.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/routes/chats.py))

All endpoints require `verify_auth` (`HTTP 401`/`403` when unauthenticated or non-loopback without credentials) and reject ambiguous legacy peer IDs with `HTTP 400`.

### `GET /api/chats/{chat_id}/messages`
- **Backward Compatibility Query Params:** `limit` (`1..200`, default `35`), `offset_id`, `search`, `media_filter`.
- **Sync v2 Forward Incremental Params:**
  - `min_id` (`int >= 0`): exclusive lower bound for ascending retrieval (`id > min_id`).
  - `max_id` (`int >= 0`): optional exclusive upper bound (`id < max_id`).
  - `direction`: `"backward"` (default) | `"forward"`.
  - `fetch_all` (`bool`): loops forward across up to bounded pages (`MAX_FORWARD_PAGES`) to retrieve bursts exceeding `limit`.
  - `reconcile_recent` (`0..200`): fetches latest `N` messages into `edited_updates` for missed-edit detection.
- **Response Additions:**
  - `"canonical_peer_id"`, `"account_id"`, `"aliases"`, `"direction"`, `"edited_updates"`, and `"sync_meta"`:
    - `"version": 2`
    - `"highest_observed_id"`: highest message ID seen from HTTP or WebSocket pushes.
    - `"reconciled_boundary_id"`: highest contiguous message ID confirmed via HTTP pagination (never jumps ahead solely due to newer WS pushes).
    - `"next_cursor"`: next `min_id` cursor for sequential burst continuation.
    - `"has_more_forward"`: boolean indicating remaining forward pages.
    - `"unread_count"`, `"read_inbox_max_id"`, `"read_outbox_max_id"`, `"revision"`.

### `POST /api/chats/{chat_id}/reconcile`
- Request body (`ReconcileChatRequest`): `{ "min_id": int, "max_id"?: int, "known_ids": number[], "window_size": int (1..200), "limit": int, "fetch_all": bool }`.
- Reconciles any missing forward gap, checks the recent `window_size` window for edits, and reports `deleted_ids` for any ID within `[min(recent), max(recent)]` present in `known_ids` but absent on Telegram. Returns `"upserts"`, `"deleted_ids"`, `"has_more_forward"`, and `"sync_meta"`.

### `POST /api/chats/{chat_id}/send`
- Request body accepts `"text"`, optional `"reply_to_msg_id"`, `"silent"`, and `"client_nonce"`.
- Returns `"success"`, `"message_id"`, `"canonical_peer_id"`, `"account_id"`, `"client_nonce"`, and `"message"`.

### `GET /api/sync/replay` & `GET /api/sync/status`
- `GET /api/sync/replay?since_seq=0&account_id=default&limit=500`: HTTP fallback replay scoped strictly to caller's verified tenant principal (`"default"` when single-tenant), returning journal events or `"reconcile_required": true`.
- `GET /api/sync/status`: returns active scoped sync session diagnostics and `journal_write_ops`.
