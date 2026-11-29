# Sync & Messaging v2 — RC3 Hotfix Qualification Report

**Pinned Qualified RC3 Runtime Commit:** `bf7649964b76f434ac68735011af7bd66f319f8c` (`feat/sync-messaging-v2`)  
**Previous RC2 Runtime Pin (Unfrozen for Hotfix):** `251150563973b4cb26addda1c762acd556150617`  
**Rollback Baseline Commit:** `cceef690f1cdb826d0273a99760db19c52903feb` (`baseline/pre-sync-v2-wip`)  
**Cutover Readiness Decision:** **READY FOR CONTROLLED PRODUCTION CUTOVER** *(all critical RC2 Stage 1 preflight blockers resolved; production DBs `backend/data/*` and live `.session` files preserved untouched)*

---

## 1. Root Fixes Implemented (WS-1, WS-2, WS-3)

### WS-1 — Lossless Message Journal ([sync_journal.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/sync_journal.py))
- Removed 512-character truncation from `chat:message_new` and `chat:message_edited` payloads in `_redact_payload_for_storage()`, preserving complete UTF-8 message bodies, Tamil/Unicode/emoji content (`ensure_ascii=False`), captions, and serialized metadata.
- Retained `MAX_DIALOG_PREVIEW_CHARS = 120` truncation strictly on `chats:dialog_delta` preview snippets.
- Added configurable per-account serialized payload byte budget (`DEFAULT_MAX_JOURNAL_BYTES_PER_SCOPE = 8,388,608` bytes via `SYNC_JOURNAL_MAX_BYTES_PER_SCOPE` or `max_bytes_per_scope`), backed by `payload_bytes INTEGER` schema auto-migration and oldest-first eviction that advances `sync_journal_meta.purged_before_seq` cleanly alongside the `2000`-event count cap and `3600s` TTL.
- Preserved single-transaction indexing, deletion redaction (`[deleted]` text + updated `payload_bytes`), and `clear_account_scope` logout cleanup.

### WS-2 — Legacy `text_truncated: true` Compatibility & Hydration
- **Exact-ID Backend Hydration:** Added `POST /api/chats/{chat_id}/messages/hydrate` ([chats.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/routes/chats.py)) guarded by `_require_authorized_chat_client` -> `_authorize_account_param`, deduplicating positive message IDs (capped `1..50`), delegating to shared `_verify_messages_by_ids` (no false tombstones on partial RPC replies), preserving HTTP `429` (`Retry-After`) on `FloodWaitError`, and indexing recovered IDs.
- **Account Swap & Logout Signalling:** Added `sync:account_changed` socket emission on client clear ([telegram_sync.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/telegram_sync.py)) and primary account replacement ([client_manager.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/telegram/client_manager.py)).
- **Frontend Normalized Recovery ([chatSyncStore.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/chatSyncStore.ts), [api.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/api.ts), [socket.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/socket.ts), [types/index.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/types/index.ts)):**
  - Never overwrites complete cached messages when a legacy `text_truncated: true` replay of the same/older revision arrives.
  - Tracks incomplete message IDs per `(accountId, canonicalPeerId)` thread scope (`incompleteIds`), prevents `reconciledBoundaryId` from falsely advancing past unhydrated IDs (`clampReconciledBoundary`), and performs zero hydration requests for lossless journal replays.
  - Hydrates incomplete IDs via single-flight `AbortController`-managed `hydrateIncomplete`, retaining pending state across HTTP `503` and `429` `Retry-After` backoff, rejecting stale responses if a newer live edit or deletion tombstone arrived in flight, and aborting/resetting cleanly on logout or account swap (`resetForAccountChange`).

### WS-3 — Reproducible Dependency Lock
- Pinned `telethon==1.45.0` in [requirements.txt](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/requirements.txt).
- Replaced non-portable `@ file:///build/...`, `-e git+ssh://...`, and missing `/tmp/telethon_check/...` paths in [requirements.lock](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/requirements.lock) with `61` pure PyPI package pins regenerated from a clean isolated virtual environment (`include-system-site-packages = false`).

---

## 2. Verification Outcomes (Executed Against Final RC3 Tree)

| Gate / Test Suite | Scope & Conditions | Outcome | Observed Timing / Notes |
| --- | --- | --- | --- |
| **Focused RC3 + Sync v2 + Chromium E2E + History (`30` tests)** | `test_sync_v2_comprehensive.py`, `test_sync_v2_adversarial.py`, `test_sync_v2_playwright.py`, `test_all.py` | **`30 passed, 0 failed`** | `55.21s`; `UI_LATENCY_MS p50=116.67 p95=141.29 p99=165.32` (`p95 < 500 ms`) |
| **Full Offline Backend Regression (`68` offline files)** | `TG_TEST_MODE=1`, excluding the `4` `:8088` UI layout files | **`576 passed, 3 skipped`** | `168.31s`, `rc=0` (skips: `test_companion_tools_m3.py` optional `telegram-fdm-proxy/` absent) |
| **Rust Core (`rust_core/Cargo.toml`)** | `cargo test` | **`11 passed, 0 failed`** | `2.10s`, `rc=0` |
| **Frontend `frontend-reui`** | `npx tsc --noEmit`, `npm run lint`, `npm run build` | **`0 errors, 0 warnings`** | `oxlint`: `0` warnings / `0` errors across `68` files (`744ms`), Vite build `rc=0` |
| **Isolated Fresh Venv (`requirements.txt` & `--no-deps -r requirements.lock`)** | Clean venv without system packages (`pip install`, `pip check`, `telethon.__version__`, normal + `-OO` import) | **`rc=0` on all checks** | `No broken requirements found.`; `telethon==1.45.0` confirmed under normal and `PYTHONOPTIMIZE=2` (`-OO`) |

### Coverage of the 11 Mandatory WS-4 Scenarios
Verified across [test_sync_v2_adversarial.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/tests/test_sync_v2_adversarial.py) (`test_rc3_lossless_journal_unicode_captions_byte_budget_and_hydration_api`, `test_ws4_*`) and Chromium E2E [test_sync_v2_playwright.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/tests/test_sync_v2_playwright.py) (`test_rc3_lossless_journal_and_legacy_hydration_e2e`):
1. Lengths `511`, `512`, `513`, `710`, and `4,096` characters preserved identically without `text_truncated`.
2. Multilingual Tamil (`தமிழ் உரை சிறப்பு செய்தி`), Unicode, and emoji preserved byte-for-byte.
3. Long video media captions & long `MessageEdited` updates preserved verbatim.
4. Chromium journal-only reconnect replay while `/reconcile` returns `503`: full `4,096`-char Tamil/emoji message rendered with **`0`** `/messages/hydrate` requests.
5. Legacy `text_truncated: true` replay encountering `503` then `429 Retry-After: 1` retries and hydrates to full exact text.
6. Complete cached message receiving truncated legacy replay of same/older revision stays intact with **`0`** hydrations.
7. Mid-hydration live `MessageEdited` and `MessageDeleted` reject stale slow `/hydrate` replies cleanly.
8. Paginated multi-page replay (`limit=2`) verified across simulated backend restart (`SyncJournal` re-opened on same DB).
9. Configured `max_bytes_per_scope = 3200` eviction verified keeping retained payload `<= 3200 B` and returning `reconcile_required=True, reason="cursor_expired"` for evicted cursors.
10. Pending hydration aborted/rejected cleanly on `sync:account_changed` replacement/logout signal.
11. Deletion redaction sets `"[deleted]"` and updates `payload_bytes`, with `403` / scope isolation verified on `/messages/hydrate`.

---

## 3. Storage Footprint Comparison (WS-5 Realistic Mixed Distribution)

Measured across **`1,000` incoming messages (`2,000` journal events: `1,000` `chat:message_new` + `1,000` compact `chats:dialog_delta`)** distributed as `80%` short (`60` chars), `15%` medium (`450` chars), `4%` long (`1,200` chars), and `1%` `4,000`-char Tamil/emoji payloads:

| Metric | RC2 Simulated (512-char cap) | RC3 Measured Lossless | Delta |
| --- | --- | --- | --- |
| `chat:message_new` serialized bytes (`1,000` msgs) | `304,917` B | `407,637` B | `+102,720` B (`+33.69%`) |
| `chats:dialog_delta` serialized bytes (`1,000` deltas) | — | `293,127` B | `120`-char preview cap preserved |
| Combined journal `payload_bytes` (`2,000` events) | — | `700,764` B | **`8.35%`** of `8 MB` (`8,388,608` B) per-scope budget |
| `text_truncated` events emitted | — | **`0`** | Zero silent truncation |
| SQLite `.db` / `-wal` (`TRUNCATE` checkpointed) | — | `1,187,840` B / `0` B | Max single event `4,218` B; RSS `27.49 -> 28.96 MB` (`+1.47 MB`) in `2.914s` |

---

## 4. Known Residual Limitations

1. **Pre-Existing Baseline UI Layout Exceptions (`:8088` UI Suites):** Unchanged from RC2 (`test_dock_breakpoint_boundary_1023_vs_1024` and `test_grid_badges_vlc_movies_series_and_settings_layout` `headerSingleRow: False` at `1280px` reproduced on `cceef69`), outside Sync v2 scope.
2. **Real-Network / Hardware Live Cutover Window:** Live production `history.db` remains unmigrated under cutover hold (`19,165,184` B); live Telegram DC smoke tests (including physical Wi-Fi drop, suspend/resume, and 24-hour observation) execute during operator cutover using commit `bf7649964b76f434ac68735011af7bd66f319f8c`.
3. **Production Deployment Target Update:** Use pinned RC3 commit **`bf7649964b76f434ac68735011af7bd66f319f8c`** in place of superseded RC2 commit `251150563973b4cb26addda1c762acd556150617` when running [SYNC_V2_PRODUCTION_CUTOVER_RUNBOOK.md](file:///home/nandha/Desktop/desktop/TG_TOOL/docs/sync_v2/SYNC_V2_PRODUCTION_CUTOVER_RUNBOOK.md).
