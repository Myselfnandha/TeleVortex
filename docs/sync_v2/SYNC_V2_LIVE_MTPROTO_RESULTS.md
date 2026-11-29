# Sync & Messaging v2 (RC2) — Staging & Live MTProto Qualification Results (WS-5)

**Pinned Runtime Release Commit:** `251150563973b4cb26addda1c762acd556150617` (`feat/sync-messaging-v2`)  
**Environment Constraint Check:** Production auth keys and live DBs preserved untouched (`prod_data_untouched = true`, `prod_sessions_untouched = true`).

---

## 1. Environment Reality & Anti-Conflict Disclosure

An inventory of `backend/sessions/` and `backend/.env` established the following facts:
- Two authorized personal user sessions exist on disk (`tg_suite_user_session.session` for `6161427514` DC5, `tg_suite_secondary_session.session` for `8982807514` DC5) plus an unauthenticated legacy placeholder (`tg_uploader.session.bak.session`, `self_id = None`).
- `BOT_TOKEN` is unset, and **no separately authorized test Telegram session** exists in this workspace.
- Following the strict qualification rule (*"Never run concurrent clients using the same production auth key"*), and because automated agent execution cannot safely toggle host Wi-Fi or suspend/resume the laptop mid-session, real-network MTProto tests against Telegram production DCs were **not** executed against personal auth keys prior to operator cutover.

Instead, all **10 scenarios** were executed end-to-end against real `TelegramSyncCoordinator`, real `SyncJournal` (SQLite WAL), real FastAPI/Socket.IO rooms, real Chromium (`playwright`), and deterministic in-memory Telethon transport doubles on isolated temporary databases.

---

## 2. Isolated Staging 10-Scenario Qualification Matrix

| # | WS-5 Scenario | Staging Verification Method | Result | Observed Evidence |
| --- | --- | --- | --- | --- |
| 1 | Live incoming & outgoing messages | `_BenchTGClient` multi-peer + Chromium Playwright E2E composer/push | **PASS (Staging)** | Outgoing send deduplicated with WS echo (`count == 1`); incoming push `p50=101.05ms, p95=112.48ms` (`test_sync_v2_playwright.py`) |
| 2 | Saved Messages | `'me'` and `PeerUser(6161427514)` resolved via `resolve_authorized_account_id` | **PASS (Staging)** | Canonicalized to `6161427514`; live `bench_rc=0` `scenarios.saved_messages = true` |
| 3 | Private DM, Basic Group, Supergroup, Channel | `PeerUser(9101)`, `PeerChat(5102)`, `PeerChannel(7703)` (`-1007703`), `PeerChannel(8804)` (`-1008804`) | **PASS (Staging)** | Official `tg_utils.get_peer_id` canonical IDs preserved & delivered (`private_dm`, `basic_group`, `supergroup`, `channel` all `true`) |
| 4 | Edits, Deletes & Read-State Updates | `MessageEdited` (normal & reverse order), `MessageDeleted` (including `chat_id=None`), `MessageRead` | **PASS (Staging)** | `edit_delete_read = true`; edits never bump `unread_count`; reverse edits blocked; unattributed deletes resolved via `sync_msg_peer_index` |
| 5 | Network Drop & Reconnect | `_connected = False -> True` transition + `trigger_recovery()` over `150`-msg backlog + `_watch_health_loop` silent reconnect test | **PASS (Staging)** | `reconnect_recovery_150_burst = true` in **`601.8 ms`**; `test_ws1` verified silent reconnect auto-triggers `catch_up()` + `sync:recovery_completed` |
| 6 | Suspend / Resume Catch-Up & Scrollback | Gap burst dispatched while offline/suspended, followed by resume + visible scrollback retention | **PASS (Staging)** | Loaded scrollback `#21` preserved while missed burst A/B reconciled (`test_sync_v2_playwright.py`) |
| 7 | Backend Restart During Message Burst | `await coord.stop()` mid-stream -> re-open `SyncJournal` on same SQLite DB -> `replay_since` | **PASS (Staging)** | `backend_restart_journal_replay = true` (`50` events page 1 + `has_more = true`) |
| 8 | Socket.IO-Only Disconnect (MTProto Healthy) | `context.set_offline(True/False)` during live dispatches + MTProto `degraded` health push | **PASS (Staging)** | Reconnect replays journal via `sync_resume`; `sync:health_changed` `degraded -> live` reflected cleanly in DOM telemetry dot |
| 9 | Multi-Page Recovery Across Delta Pages | `limit=50` pagination across `314` queued events (`150+` messages + dialog deltas) + concurrent live write | **PASS (Staging)** | `7` pages `[50, 50, 50, 50, 50, 50, 14]` replayed completely without skipping concurrent writes (`replayCursor` isolation) |
| 10 | Multi-Account & Multi-Tenant Isolation | Dual active sessions (`tenant_a/6161427514` & `tenant_b/8982807514`) + HTTP/Socket `authorize_account_scope` | **PASS (Staging)** | Zero cross-tenant bleed (`multi_tenant_isolation = true`); `403`/`forbidden_*` returned on cross-account access |

---

## 3. Operator Live-Telegram Smoke Prerequisite (Pre-Cutover / Separate Test Session)

Before switching the RC2 build to permanent live traffic:
1. Authorize a dedicated non-production test account (`tg_test_staging.session`) on an isolated DB directory or run during the single-client cutover window (`tg-power-suite.service` only, zero concurrent scripts sharing the session key).
2. Execute scenarios 1–6 (send/receive DM, Saved Messages, group, channel, edit, delete, read ack, physical Wi-Fi off 15s -> on, brief suspend -> resume) and verify final messages match the Telegram Desktop/Mobile client identically.
