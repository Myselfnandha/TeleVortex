# Sync & Messaging v2 — Performance & Resource Efficiency Comparison

All Sync v2 numbers below were measured directly via reproducible scripts in this workspace and Playwright telemetry on the production bundle build (`vite v8.3.4`).

## 1. Socket.IO Hot-Path Network Payload Comparison

Measured by comparing serialized Socket.IO message-arrival dialog update payloads against actual saved workspace dialog snapshots:

| Scenario | Legacy Broadcast (`chats:dialog_updated`) | Sync v2 (`chats:dialog_delta`) | Improvement |
| --- | --- | --- | --- |
| Snapshot with `370` dialogs ([backup `chats_cache.json`](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/data/backups/pre_sync_v2_20261129_230528/chats_cache.json)) | `93,318` bytes per event | `401` bytes per event | **99.57% reduction (232.7x smaller)** |
| Small `5`-dialog snapshot (`backend/data/chats_cache.json`) | `1,650` bytes per event | `401` bytes per event | **75.70% reduction (4.1x smaller)** |

*Note:* `chats:dialog_updated` (`chats.py:274`) is no longer emitted on message arrival or read updates; it is restricted solely to explicit background full-dialog refreshes (`_refresh_chats_background`).

## 2. Database & Disk Write Amplification (50 Rapid Events)

Measured in isolated WAL SQLite + temp disk cache directories across 50 consecutive message/catalog mutations:

| Operation (50 Rapid Events) | Pre-Sync-v2 Pattern | Sync v2 Architecture | Observed Write Reduction |
| --- | --- | --- | --- |
| Cinema video cache updates ([cinema_catalog.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/cinema_catalog.py)) | `3` to `4` duplicate alias rows written per chat (Saved Messages had `4` keys: `'me'`, `'6161427514'`, `'-6161427514'`, `'-1006161427514'`) | `1` canonical scoped row in `cinema_videos_cache` (`PK(user_id, account_id, chat_id)`); total elapsed `231.16` ms (`4.62` ms/update) | **66.7% to 75.0% fewer SQLite rows**; migration reduced real `history.db` rows from `255` -> `137` (`-46.3%`) |
| Dialog disk cache flushes ([chats.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/routes/chats.py)) | Synchronous `json.dump` on every dialog update (`50` disk writes) | In-RAM delta update + `5.0s` debounced background `asyncio.to_thread` atomic write (`_schedule_disk_cache_save`); observed `1` `json.dump` call across `50` delta updates (tested with `0.2s` window) | **98.0% fewer disk flushes (`50 -> 1`)** |

## 3. Sync Event Pipeline Throughput, CPU, Latency & Memory (500 Messages)

Measured across `500` consecutive `NewMessage` events processed through `TelegramSyncCoordinator` + `SyncJournal` (generating `1,000` Socket.IO events: `500` `chat:message_new` + `500` `chats:dialog_delta`, plus indexing and full replay of all `1,000` events):

| Benchmark Run | SQLite Opens / Message | Wall Time (`500` msgs) | Avg Wall Latency / Event | Python Process CPU Time | Peak Traced Python Heap (`tracemalloc`) | Process RSS (`ru_maxrss` before -> after) | Resulting WAL SQLite DB Size |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Initial Multi-Connection Sync v2 Prototype** (`task-2052`) | `5` separate `aiosqlite` connects / `4` commits | `26,009.17` ms | `52.018` ms | `25,093.52` ms | `1,858.7` KiB *(cursor expired at 500)* | `155,100 -> 159,708` KiB (`+4,608` KiB) | `499,712` B |
| **Optimized Single-Transaction `record_incoming_message_tx()`** (`task-2076`) | **`1` SQLite connect & `1` atomic commit** | **`7,560.49` ms** | **`15.121` ms** | **`7,305.48` ms** | `4,735.0` KiB *(includes full `1,000`-event replay)* | `154,932 -> 167,348` KiB (`+12,416` KiB) | `823,296` B |
| **Optimization Gain** | **5x fewer connects, 4x fewer commits** | **3.44x faster** | **-70.9% latency** | **-70.9% CPU time** | Bounded `MAX_JOURNAL_EVENTS_PER_SCOPE = 2000` | `+12.1 MiB` max RSS delta under 500-msg burst + 1,000-event replay | Bounded < `1 MiB` per scope |

## 4. Client Polling & Request Frequency

Static audit (`rg -n "setInterval|setTimeout"` across [chatSyncStore.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/chatSyncStore.ts), [socket.ts](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/services/socket.ts), [DockedTelegramChat.tsx](file:///home/nandha/Desktop/desktop/TG_TOOL/frontend-reui/src/components/DockedTelegramChat.tsx)) and runtime verification in `test_sync_v2_playwright.py` confirm:
- **Zero `setInterval` timers** anywhere in messaging sync modules.
- **Healthy Socket.IO state (`syncHealth === 'live'`) or hidden tab (`document.visibilityState === 'hidden'`) or unmounted chat (`activeScopeKey === null`):** **`0` HTTP poll requests/minute** (`fallbackPollsExecuted === 0`, verified over idle window in Chromium E2E).
- **Degraded push state (`!socketService.isConnected`) with visible active chat only:** bounded single-flight backoff timer at `[5,000, 10,000, 20,000, 30,000] ms + [0..500] ms` jitter, immediately cancelled on tab hide (`visibilitychange`), chat switch (`setActiveThread`), offline event, or Socket reconnect.
- **Secondary / Turbo download clients:** `receive_updates=False`, `catch_up=False`, `_download_only=True` prevents redundant MTProto update processing on secondary download sessions.
