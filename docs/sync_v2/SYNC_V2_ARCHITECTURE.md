# Sync & Messaging v2 — Architecture Overview

Sync & Messaging v2 replaces fragmented peer keys, destructive full-array updates, and ad-hoc Telethon event callbacks with a deterministic, tenant- and account-isolated synchronization pipeline spanning MTProto, SQLite WAL persistence, authenticated Socket.IO rooms, incremental HTTP pagination, and a normalized React external store.

## System Architecture

```mermaid
flowchart TD
    MT["Telethon MTProto Primary Client (receive_updates=True, catch_up=True)"] -->|"NewMessage / Edited / Deleted / Read"| COORD["TelegramSyncCoordinator & AccountSyncSession"]
    DL["Download / Turbo Clients (receive_updates=False, _download_only=True)"] -.->|"No update handlers attached"| COORD
    COORD --> PEER["PeerResolver & PeerRegistry (utils.get_peer_id / utils.resolve_id)"]
    COORD --> SERIAL["message_serializer.py"]
    COORD --> TX["SyncJournal.record_incoming_message_tx (WAL SQLite)"]
    TX --> IDX["sync_msg_peer_index"]
    TX --> WM["sync_peer_watermarks (observed vs reconciled)"]
    TX --> JRN["sync_event_journal (bounded seq per tenant/account)"]
    COORD --> CACHE["chats.py in-RAM delta + 5.0s debounced chats_cache.json"]
    COORD --> CIN["Isolated Cinema Background Task (cinema_catalog.py)"]
    COORD -->|"emit_scoped_event (user_<uid> / legacy_admin)"| SIO["Socket.IO Server (sync_resume -> sync:replay_batch)"]
    NET["NetworkMonitor / Auth / ClientManager"] -->|"reconnect / startup / logout"| COORD
    HTTP["HTTP API (/api/chats/*/messages, /reconcile, /sync/replay)"] --> TX
    SIO -->|"v2 deltas"| STORE["frontend-reui ChatSyncStore (normalized by accountId::canonicalPeerId)"]
    HTTP -->|"forward / backward paging & reconcile"| STORE
    STORE --> UI["DockedTelegramChat / DockedChannelPicker / CinemaView"]
```

## Module Responsibilities

### 1. Identity Unification Layer ([peer_identity.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/peer_identity.py))
- Uses Telethon's official `telethon.utils.get_peer_id()` and `telethon.utils.resolve_id()` exclusively to construct and decompose marked peer IDs (`PeerUser`, `PeerChat`, `PeerChannel`).
- Resolves Saved Messages (`"me"`, `"self"`, `"saved"`) strictly from the client's authorized Telegram identity via `resolve_authorized_account_id(client)` (`get_me()` or `_cached_self_user_id`), with zero references to `client.session.user_id`.
- Scopes runtime peer registries in `(tenant_id, account_id)` buckets (`PeerRegistry`), triggers single-flight cold-cache `get_dialogs` warmup when Telethon raises missing-entity errors, and raises `AmbiguousPeerIdError` (mapped to HTTP `400`) when an unmarked numeric ID matches multiple peer types or cannot be disambiguated.

### 2. Transactional Migration Layer ([sync_migration.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/sync_migration.py))
- Creates an online SQLite backup (`sqlite3.Connection.backup()`) prior to mutation.
- Upgrades `cinema_videos_cache` schema to `PRIMARY KEY (user_id, account_id, chat_id)` inside a `BEGIN IMMEDIATE` transaction.
- Merges union of valid video items across legacy alias rows (including Saved Messages variants), removes SQLi/malformed junk rows and empty legacy aliases, preserves ambiguous non-empty bare numeric rows without guessing, and records idempotent state in `sync_migrations_ledger`.

### 3. Unified Sync Engine ([telegram_sync.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/telegram_sync.py))
- Coordinates account-scoped sessions keyed by `(tenant_id, account_id)` across both legacy single-tenant (`TelegramClientManager`, `_attach_sniffer`) and multi-tenant (`MultiTenantTelegramManager`) clients.
- Guarantees startup ordering: attaches `NewMessage`, `MessageEdited`, `MessageDeleted`, and `MessageRead` handlers before executing single-flight `run_catch_up_single_flight()` with bounded retries, exponential backoff, and `FloodWaitError` handling.
- Refuses attachment on download/streaming-only clients (`_download_only=True` or `_turbo_role == "turbo"` without explicit opt-in) and tears down handlers cleanly on logout, account replacement (`clear_scope_state=True`), reconnect, and shutdown.
- Deduplicates events across primary and secondary clients (`Dedup` + journal `INSERT OR IGNORE`) and isolates Cinema catalog updates into supervised background tasks.

### 4. Durable Journal & Incremental API ([sync_journal.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/sync_journal.py), [chats.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/routes/chats.py), [socket_handlers.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/socket_handlers.py))
- Persists bounded per-scope event streams in SQLite WAL (`sync_event_journal`, `sync_journal_meta`) with monotonic `seq` cursors and explicit `purged_before_seq` tracking for expiration detection.
- Consolidates incoming message persistence (`sync_msg_peer_index`, `sync_peer_watermarks`, `chat:message_new`, `chats:dialog_delta`) into a single SQLite transaction (`record_incoming_message_tx()`).
- Maintains three independent watermark values per `(tenant_id, account_id, canonical_peer_id)`: `highest_observed_id`, `reconciled_boundary_id`, and `next_reconcile_cursor`. WebSocket pushes advance `highest_observed_id` only; HTTP forward pagination (`min_id`, `max_id`, `direction=forward`, `fetch_all`) advances `reconciled_boundary_id` only across contiguously confirmed messages.
- Uses shared [message_serializer.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/message_serializer.py) across HTTP routes and live Socket.IO events.

### 5. Unified Frontend Sync Store ([chatSyncStore.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/chatSyncStore.ts), [socket.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/socket.ts), [api.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/api.ts))
- Normalizes messages per `(accountId, canonicalPeerId)` with `messagesById` map, alias index (`aliasIndex`), `deletedIds` tombstones, and `optimisticByNonce` queue.
- Guards rapid chat switching via `activeEpoch` checks before applying async HTTP responses and deduplicates overlapping reconciliation calls via `inFlightRequests`.
- Consumes [DockedTelegramChat.tsx](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/components/DockedTelegramChat.tsx), [DockedChannelPicker.tsx](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/components/DockedChannelPicker.tsx), and [CinemaView.tsx](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/views/CinemaView.tsx) with scrollback preservation, DOM scroll-anchor restoration on prepends, jump-to-latest unread counter, and degraded-only visibility-aware fallback polling (`5s -> 10s -> 20s -> 30s`).
