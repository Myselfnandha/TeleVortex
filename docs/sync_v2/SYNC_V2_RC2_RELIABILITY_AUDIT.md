# Sync & Messaging v2 (RC2) — Reliability, Protocol & Security Audit

**Pinned Runtime Release Commit:** `251150563973b4cb26addda1c762acd556150617` (`feat/sync-messaging-v2`)  
**Pre-Sync-v2 Rollback Baseline:** `cceef690f1cdb826d0273a99760db19c52903feb` (`baseline/pre-sync-v2-wip`)  
**Python Runtime Mode Verified:** Normal & `PYTHONOPTIMIZE=2` (`python -OO`, matching `tg-power-suite.service`)

---

## 1. WS-1 — Telethon 1.45.0 MTProto Recovery & Health Separation

### Root Source Audit (`telethon 1.45.0`)
Direct inspection of the installed Telethon library revealed two critical recovery behaviors:

1. **`catch_up()` is asynchronous enqueue-only** (`telethon/client/updates.py:248-262`): calling `await client.catch_up()` pushes `UpdatesTooLong()` onto `self._updates_queue` and returns immediately before `_update_loop()` executes `updates.getDifference` / `channels.getChannelDifference` or dispatches missed messages to handlers. Emitting `sync:recovery_completed` right after `await client.catch_up()` returns can race ahead of actual update dispatch.
2. **`_handle_auto_reconnect()` has a dead early return** (`telethon/client/updates.py:664-674`): Telethon returns before reaching `await self.catch_up()`, so silent internal MTProto reconnects restore the TCP/MTProto socket without triggering difference recovery on their own.

### Implemented Hardening (`backend/app/services/telegram_sync.py`)
- **`evaluate_client_sync_health(client)`**: Separates **transport connectivity** (`is_connected()`) from **update-loop health** (`_updates_handle.done()`, `_updates_error`, `_message_box.getting_diff_for`, `_message_box.possible_gaps`, `_updates_queue.qsize()`), classifying health into `live`, `recovering`, `degraded`, or `disconnected`.
- **`wait_for_catch_up_settled(client, ...)`**: After `await client.catch_up()`, waits until Telethon's update queue drains, `getting_diff_for` clears, and any dispatched handler coroutines settle (or detects `_update_loop` exit / timeout).
- **`AccountSyncSession.trigger_recovery(reason=...)` & `run_catch_up_single_flight(...)`**:
  - Emits `sync:recovery_started`.
  - Runs single-flight bounded retry/backoff `catch_up()` + settling verification.
  - Emits `sync:recovery_completed` **only** when catch-up and update settling both succeed (`updates_settled: True`), never on failure or unsettled timeout.
- **`AccountSyncSession._watch_health_loop()`**: Dedicated watcher task (`_watch_task`, isolated from `_active_tasks` shutdown drain) detects:
  - Update-loop failure while MTProto TCP remains connected (`sync:health_changed` -> `degraded` even while Socket.IO stays connected).
  - Silent `is_connected(): False -> True` auto-reconnect transitions, automatically scheduling `trigger_recovery(reason="mtproto_reconnected")`.
- **Pre-connect safety (`_post_attach`)**: Checks `client.is_connected()` before invoking `resolve_authorized_account_id(allow_rpc=is_conn)` so pre-connect attach never blocks on RPC `get_me()`.
- **UI Health Telemetry (`frontend-reui/src/services/socket.ts`, `chatSyncStore.ts`, `DockedChannelPicker.tsx`)**: Listens for `sync:health_changed` and `sync:recovery_started`, propagates `[data-testid="sync-health-dot"][data-sync-health="live|recovering|degraded|disconnected"]`, and triggers visible-chat reconciliation fallback when `syncHealth === 'degraded'` even while Socket.IO stays connected.

---

## 2. WS-3 — Event Protocol Adversarial Hardening

All protocol edge cases were verified via dedicated backend adversarial tests ([test_sync_v2_adversarial.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/tests/test_sync_v2_adversarial.py)) and real Chromium E2E tests ([test_sync_v2_playwright.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/tests/test_sync_v2_playwright.py)):

| Adversarial Case | Protection Mechanism | Verified Location |
| --- | --- | --- |
| Live events arriving during paginated `sync:replay_batch` | Track separate `replayCursor` (`batch.next_seq`) independently from `lastAppliedSeq` + `seenEventIds` dedup | [socket.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/socket.ts) |
| Global SQLite `seq` gaps across accounts/tenants | `replay_since` computes `next_seq` over scoped rows + checks `purged_before_seq` & `stale_cursor_min_seq` rather than assuming contiguous IDs | [sync_journal.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/sync_journal.py) |
| Multiple tenants sharing one Telegram account | `event_id` includes `tenant_id` (`msg_new:{tenant_id}:{account_id}:{peer}:{msg_id}`) across all event builders | [telegram_sync.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/telegram_sync.py) |
| Out-of-order / reverse-arrival edits | `chatSyncStore.ts` guards `edit_date` timestamps (`parseEditDateMs`), ignoring older edits over newer local revisions | [chatSyncStore.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/chatSyncStore.ts) |
| `delete-before-new` & `delete-before-edit` | Tombstones pre-created even for unloaded threads so delayed `NewMessage` / `MessageEdited` never resurrects deleted IDs | [chatSyncStore.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/chatSyncStore.ts) |
| Newest message or entire window deleted | `reconcile_chat_state` computes `deleted_ids` over sorted `known_ids` up to newest boundary + verifies ambiguity via `client.get_messages(..., ids=...)` | [chats.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/routes/chats.py) |
| Old loaded scrollback deleted past journal expiry | Bounded sorted `known_ids` sample includes oldest loaded + recent window (`<= 200` UI / `<= 500` HTTP) | [chatSyncStore.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/chatSyncStore.ts), [chats.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/routes/chats.py) |
| Incomplete Telegram response tombstone risk | Explicit guard in `reconcile_chat_state`: incomplete `TotalList([], total > 0)` / RPC failure aborts deletion emission (`deleted_ids = []`) | [chats.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/routes/chats.py) |
| Stale `GET /api/chats` snapshot racing with `chats:dialog_delta` | `dialogDeltaWatermarks` per scope prevents older HTTP `setDialogs` snapshots from clobbering newer unread/preview deltas | [chatSyncStore.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/chatSyncStore.ts) |
| Cinema add/delete background task race & account swap | Per-peer asyncio locks (`_cinema_locks` in `AccountSyncSession`, `_peer_write_locks` in `CinemaCatalog`) + `_generation` fencing on stop/replace | [telegram_sync.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/telegram_sync.py), [cinema_catalog.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/cinema_catalog.py) |

---

## 3. WS-4 — Authorization, Input Bounds & Resource Controls

- **Per-Account Ownership Authorization (`authorize_account_scope`)**: Implemented in [peer_identity.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/peer_identity.py) and enforced across HTTP message/sync/reconcile/send/read endpoints ([chats.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/routes/chats.py)), Socket.IO `sync_resume` ([socket_handlers.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/socket_handlers.py)), and media playback grants ([playback_grants_v3.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/routes/playback_grants_v3.py)). Rejects unauthorized cross-tenant or unowned `account_id` values with `403` / `forbidden_*`.
- **Bounded API & Journal Inputs**:
  - `ReconcileChatRequest`: `known_ids` capped at `<= 500`, `window_size` `1..200`, `limit` `1..200`.
  - `GET /api/sync/replay`: `limit` clamped `1..500`.
  - `SyncJournal`: `MAX_JOURNAL_TEXT_CHARS = 512`, dialog preview capped at `120` chars, `JOURNAL_TTL_SECONDS = 3600.0` (reduced from `86400s`), `MAX_JOURNAL_EVENTS_PER_SCOPE = 2000`, `MAX_MSG_INDEX_PER_SCOPE = 50000`, `MSG_INDEX_TTL_SECONDS = 7 * 86400.0`.
  - **Deletion Redaction**: Recording `chat:message_deleted` immediately redacts text payloads of prior `chat:message_new` / `chat:message_edited` journal entries for those deleted IDs (`_redact_deleted_from_journal_locked`) and deletes their `sync_msg_peer_index` rows.
  - **Logout & Replacement Cleanup**: `clear_account_scope` removes `sync_event_journal`, `sync_journal_meta`, `sync_msg_peer_index`, and `sync_peer_watermarks` rows for `(tenant_id, account_id)` and issues `PRAGMA wal_checkpoint(TRUNCATE);`.

---

## 4. Verification Summary (Observed Test Execution Results)

| Suite / Gate | Scope & Mode | Result | Notes |
| --- | --- | --- | --- |
| Offline Backend Regression Sweep | `68` offline test files under `TG_TEST_MODE=1` | **`574 passed, 3 skipped`** (`161.67s`, `rc=0`) | The `3` skips are `test_companion_tools_m3.py` lines `109, 125, 143` (optional `telegram-fdm-proxy/` absent). `test_all.py::test_database_history` resolved (`14/14` passed in `test_all.py`). |
| Focused Sync v2 + E2E + History Gate | `test_sync_v2_comprehensive.py`, `test_sync_v2_adversarial.py`, `test_sync_v2_playwright.py`, `test_all.py` | **`28 passed`** (`43.06s`, `rc=0`) | Includes real Chromium UI verification and `UI_LATENCY_MS p95=112.48ms`. |
| Isolated `:8088` Staging UI Suites | `test_challenger_m1_empirical.py`, `test_challenger2_m1_adversarial.py`, `test_challenger2_m1_deep.py`, `test_voice_session_ui.py` | **`14 passed, 2 failed`** (`68.23s`) | Backed by temp DB copies + mocked Cinema/Continue Watching; `test_challenger_m1_empirical` `5/5`, `test_challenger2_m1_deep` `5/5`. Baseline exceptions documented below. |
| Rust Core (`rust_core/Cargo.toml`) | `cargo test` | **`11 passed, 0 failed`** (`2.11s`, `rc=0`) | — |
| Frontend Typecheck / Lint / Build | `npx tsc --noEmit`, `npm run lint`, `npm run build` | **`0 errors, 0 warnings`** (`rc=0`) | `oxlint`: `0` warnings / `0` errors across `68` files. |
| Production Optimizer Smoke Test | `venv/bin/python -OO` (`PYTHONOPTIMIZE=2`) import + CLI dryrun | **`rc=0` (`OPT2_IMPORT_OK`)** | All Sync v2 modules & FastAPI startup verified with assertions stripped. |

### Documented Baseline Exceptions (Isolated `:8088` UI Suites)
Verified via `git diff baseline/pre-sync-v2-wip` that neither failure was introduced by Sync v2 (`DockedContinueWatching.tsx` diff = `0` lines; `CinemaView.tsx` only added Sync v2 socket refresh listeners):
1. `test_challenger2_m1_adversarial.py::test_dock_breakpoint_boundary_1023_vs_1024`: Pre-existing `CinemaView.tsx` responsive effect (`lines 451-458`) sets `setContinueWatchingOpen(false)` when narrowing to `1023px` and does not restore it upon widening back to `1024px`.
2. `test_voice_session_ui.py::test_grid_badges_vlc_movies_series_and_settings_layout`: Pre-existing `CinemaView.tsx` header bar wraps >`64px` height at `1280x800` when selection action pills and `Done` toggle co-exist (`headerSingleRow: False`).
