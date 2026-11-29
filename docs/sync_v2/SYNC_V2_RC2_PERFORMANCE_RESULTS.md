# Sync & Messaging v2 (RC2) — Performance, Latency & Resource Qualification (WS-6 & WS-4)

**Pinned Runtime Release Commit:** `251150563973b4cb26addda1c762acd556150617` (`feat/sync-messaging-v2`)  
**Target UI Latency Gate:** `p95 < 500 ms`

---

## 1. End-to-End Browser UI Latency & Idle Network Gate

Measured in Chromium against compiled `frontend-reui/dist` served by isolated FastAPI + Socket.IO ([test_sync_v2_playwright.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/tests/test_sync_v2_playwright.py)):
- **25-message sequential live-push UI benchmark (`test_sync_v2_adversarial_ui_protocols_and_latency`):**
  - **`p50`:** **`101.05 ms`**
  - **`p95`:** **`112.48 ms`** *(passes `< 500 ms` gate by 4.45x)*
  - **`p99`:** **`135.16 ms`**
- **Idle Polling Suppression (`test_sync_v2_e2e_browser_workflows`):** `0` `/messages` or `/reconcile` HTTP requests over `3,000 ms` with the active chat closed.

---

## 2. Recovery Speed, Payload Reduction & Sustained Burst Load

Measured on isolated SQLite WAL + `TelegramSyncCoordinator` benchmark:

| Metric | Observed Measurement | Notes / Test Setup |
| --- | --- | --- |
| Reconnect recovery time (`150`-message missed burst) | **`601.8 ms`** | Full `catch_up()` + journal tx + emit + settle verification |
| Multi-page journal replay (`limit=50`) | **`7` pages** (`[50, 50, 50, 50, 50, 50, 14]`) | `314` scoped events across page boundaries without skips |
| Healthy idle CPU (`2.0s` active window) | **`0.036%`** | Watchdog + `AccountSyncSession` attached (`0` messages) |
| Idle RSS memory (`VmRSS`, start -> end) | **`149.99 MB -> 150.00 MB`** (`+0.01 MB`) | Zero leak when idle |
| Sustained `2,600`-message load (`5,200+` journal writes) | **`19.477s` wall (`19.535s` CPU, `133.5 msg/s`)** | Full durable SQLite commits + watermarks + msg-peer indexing |
| RSS delta over `2,600`-message load | **`154.32 MB -> 181.70 MB`** (`+27.38 MB`) | Bounded Python/asyncio object headroom |
| Concurrent 32 MB stream throughput during `200`-msg burst | **`32.5 MB/s`** | In-process asyncio pipe while sync burst writes SQLite; Rust `tg-rust-core` streaming executes out-of-process on `:8099` (`11/11` `cargo test` ok) |
| Legacy 370-dialog snapshot vs Sync v2 dialog delta | **`93,318 B` -> `446 B`** (**`99.52%`** reduction) | `chat:message_new` payload size: **`474 B`** |

---

## 3. SQLite Database & WAL Sizing Behavior (WS-4 Realistic Bounds)

After `2,600` sustained `800`-char incoming messages (benchmark caps `max_events_per_scope = 500`, `max_index_per_scope = 1000`, journal text cap `MAX_JOURNAL_TEXT_CHARS = 512`, `JOURNAL_TTL_SECONDS = 3600.0`):
- **Row retention after load:** `sync_event_journal = 504` rows, `sync_msg_peer_index = 1002` rows.
- **Measured on-disk footprint after load:** Main `.db = 794,624 bytes` (`776 KB`), `-wal = 0 bytes`, `-shm = 0 bytes` (automatic `PRAGMA wal_checkpoint(PASSIVE);` every `200` writes prevented WAL growth).
- **Post-logout cleanup (`clear_account_scope`):** Runs `PRAGMA wal_checkpoint(TRUNCATE);` cleanly checkpointing `-wal`. **Important SQLite behavior caveat:** deleting rows reduces logical rows to `0` while internal `.db` free pages (`794,624` bytes) remain allocated for reuse until an explicit `VACUUM` runs; therefore disk footprint is governed by peak active retention (production defaults `MAX_JOURNAL_EVENTS_PER_SCOPE = 2000`, `MAX_MSG_INDEX_PER_SCOPE = 50000`, `MAX_JOURNAL_TEXT_CHARS = 512`, plus any unrelated `cinema_videos_cache` rows), NOT solely by event count alone.

---

## 4. `test_database_history` Resolution & Isolated `:8088` UI Regression Status

- **`test_all.py::test_database_history` RESOLVED:** Preserved `upload_history.chat_id` `TEXT` string contract aligning DB, `frontend-reui/src/types/index.ts` (`chat_id: string`), and `HistoryView.tsx` (`title={item.chat_name || item.chat_id}`). `backend/tests/test_all.py` passes **`14/14` (`100%`)**.
- **Previously excluded `:8088` UI modules (isolated staging server backed by copied DBs + mocked Cinema/Continue Watching):** **`14 passed, 2 failed`** in `68.23s`:
  - `test_challenger_m1_empirical.py`: **`5/5 PASSED`**
  - `test_challenger2_m1_deep.py`: **`5/5 PASSED`**
  - `test_challenger2_m1_adversarial.py`: **`4/5 PASSED`** (`test_dock_breakpoint_boundary_1023_vs_1024` baseline exception — pre-existing `CinemaView.tsx` lines `451-458`)
  - `test_voice_session_ui.py`: **`0/1 PASSED`** (`test_grid_badges_vlc_movies_series_and_settings_layout` baseline exception — pre-existing `CinemaView.tsx` header wraps >`64px` at `1280px` width when selection pill group + `Done` button render simultaneously)
