# Sync & Messaging v2 — Release Qualification & Cutover Runbook

**Development Branch:** `feat/sync-messaging-v2`  
**Rollback Baseline Tag/Branch:** `baseline/pre-sync-v2-wip` (`cceef690f1cdb826d0273a99760db19c52903feb`), off `main` (`d8ba219aaeb077c86e40e7f41496b9f76c16d08d`)  
**Production Deployment Status:** **HELD (NOT DEPLOYED)** — `tg-power-suite.service` and `tg-rust-core.service` remain `inactive` in this environment, and live production DBs (`backend/data/*`) and live `.session` files were preserved untouched for final operator approval.

---

## 1. Qualification Gate Verdict: **CONDITIONAL GO (Staged Software Qualified; Live Cutover Validation Required)**

### What Is Verified & Passing (Post-Final-Edit)
- **Sync v2 Unit & Integration (`7/7 PASSED`):** Identity unification, official Telethon utils, `history.db` backup migration/idempotency/rollback, handler-before-catch-up ordering, backoff/`FloodWaitError`, multi-session dedup, download-client update suppression, Cinema failure isolation, WAL journal replay/expiry, incomplete delete attribution, 135-msg multi-page forward burst, independent boundaries, Socket/HTTP security isolation, account replacement cleanup, optimistic send race (`10.55s`).
- **Sync v2 Real-Browser E2E (`1/1 PASSED` in Chromium against Vite prod build):** Initial load, scrollback prepend & scroll anchor preservation, live WS arrival while scrolled up (`[data-testid="chat-jump-to-latest"]`), live edit, unattributed live delete, optimistic dedup, rapid chat switch stale-response guard, offline gap + reconnect catch-up, zero idle fallback polling (`31.98s`).
- **Offline Backend Regression Sweep (`566 PASSED`, `1` pre-existing failure, `3` decoupled companion skips across `66` modules):** Zero regressions introduced across existing upload, auth, streaming, seek, Turbo, series tracker, or Socket suites (`160.95s`).
- **Rust Core (`11/11 PASSED`, `2.10s`) & `frontend-reui` Build (`tsc` + `oxlint` `0 warnings / 0 errors` + Vite `2.33s` build, `rc=0`).**
- **Performance & Write Amplification Measured:** Socket dialog hot-path payload reduced by **99.57%** (`93,318` B -> `401` B on 370-dialog snapshot); single-transaction `SyncJournal` cuts 500-event latency **3.44x** (`52.018` ms/event -> `15.121` ms/event); `cinema_videos_cache` reduces to **1** canonical row/chat; `chats_cache.json` flushes coalesce `50 -> 1` disk write.

### Explicit Unresolved Limitations & Deferrals
1. **No Live Telegram Network Cutover Verification Yet:** Live production DBs (`backend/data/*`) and live `.session` files (`backend/sessions/tg_suite_user_session.session`) were kept untouched under the production hold, and `tg-power-suite.service` was not started against real Telegram MTProto servers to avoid mutating live session state or risking `AuthKeyDuplicatedError` / SQLite session locks before operator approval. Real-account live push, real `catch_up()`, and Wi-Fi toggle validation must run during the approved cutover window below.
2. **Pre-existing Baseline Test Failure (`test_all.py::test_database_history`):** Fails identically on `cceef69` (`'98765' == 98765` int-vs-str comparison against `TEXT` SQLite column). Preserved untouched out of Sync v2 scope.
3. **Live-`:8088` Legacy Playwright Suites (`4` files):** `test_challenger_m1_empirical.py`, `test_challenger2_m1_adversarial.py`, `test_challenger2_m1_deep.py`, and `test_voice_session_ui.py` require a running server on `http://localhost:8088/` and should be re-run against `:8088` during staging cutover.
4. **`18` Unconfirmable Bare Legacy Rows in `history.db`:** Preserved safely without guessing `PeerUser` vs `PeerChannel`; they self-heal lazily whenever opened by an authenticated Telegram client.

---

## 2. Production Migration & Cutover Procedure (Upon Approval)

1. **Take fresh online pre-cutover backup** (or confirm existing backup under `backend/data/backups/`) with service stopped or via SQLite `Connection.backup()`:
   ```bash
   sudo systemctl stop tg-power-suite.service
   ```
2. **Switch repository cleanly to `feat/sync-messaging-v2` (`frontend-reui/dist` built cleanly) and run idempotent cache migration:**
   ```bash
   ./venv/bin/python -c "import sys; sys.path.insert(0, 'backend'); from app.services.sync_migration import migrate_cinema_cache; import app.config as cfg; rep = migrate_cinema_cache(cfg.DB_PATH, chats_cache_path=cfg.DATA_DIR / 'chats_cache.json', account_id=<TELEGRAM_USER_ID>); print(rep.to_dict())"
   ```
   *(Replace `<TELEGRAM_USER_ID>` with the authorized Telegram account integer ID, or omit `account_id` if upgrading schema without resolving `'me'`.)*
3. **Start services and execute live cutover smoke test:**
   ```bash
   sudo systemctl start tg-power-suite.service
   ```
   - Verify `GET /api/sync/status` shows active primary session (`receive_updates=True`, zero handlers on Turbo clients).
   - Send/receive a live Telegram message, edit it, delete it, toggle Wi-Fi offline/online, verify `[data-testid="sync-health-dot"]` returns to `live` and missed messages recover without duplicate rows.
   - Optionally execute the `4` `:8088` Playwright UI regression suites against the restarted instance.

## 3. Instant Rollback Procedure

If any anomaly occurs during or after cutover:

```bash
# 1. Stop application service
sudo systemctl stop tg-power-suite.service

# 2. Restore SQLite database atomically from pre-cutover backup
./venv/bin/python -c "import sys; from pathlib import Path; sys.path.insert(0, 'backend'); from app.services.sync_migration import rollback_from_backup; rollback_from_backup(Path('backend/data/history.db'), Path('backend/data/backups/pre_sync_v2_20261129_230528/history.db'))"

# 3. Revert git working tree / branch to verified baseline and rebuild UI
git checkout baseline/pre-sync-v2-wip
(cd frontend-reui && npm run build)

# 4. Restart service
sudo systemctl start tg-power-suite.service
```
