# Sync & Messaging v2 (RC2) — Final Release Decision

**Release Candidate:** RC2 — Pinned commit **`251150563973b4cb26addda1c762acd556150617`** (`feat/sync-messaging-v2`)  
**Rollback Baseline:** **`cceef690f1cdb826d0273a99760db19c52903feb`** (`baseline/pre-sync-v2-wip`)  
**Decision:** **CONDITIONAL GO FOR PRODUCTION CUTOVER (Qualified Offline, Staging & Dry-Run; Execute Single-Client Live Telegram Smoke During Cutover Window)**

---

## 1. Qualification Gate Scorecard

| Workstream | Requirement Summary | Status | Key Observed Evidence |
| --- | --- | --- | --- |
| **WS-1** | Telethon 1.45.0 `catch_up()` audit, settling gate, silent reconnect auto-recovery, transport vs update health separation | **PASSED** | `test_ws1` (`test_sync_v2_adversarial.py`), `-OO` clean import, Chromium `[data-sync-health]` DOM check |
| **WS-2** | Saved Messages union provenance, quarantine of unresolved legacy bare keys, unmapped tenant isolation, CLI DB path | **PASSED** | Live `history.db` copy `255 -> 121` rows + `16` quarantined (`910` videos, ZERO canonical contamination), `516` session peers resolved, idempotent noop verified, `--rollback-from` verified |
| **WS-3** | Adversarial protocol suite (paginated replay + live events, seq gaps, unique IDs, reverse edits, delete-before-new/edit, incomplete response guard, Cinema lock fencing) | **PASSED** | `test_ws3_*` & `test_sync_v2_adversarial_ui_protocols_and_latency` PASSED (`28/28` focused suite passed) |
| **WS-4** | Account-level authorization on HTTP & Socket, payload/known_ids/replay bounds, redaction on delete, WAL checkpoint & DB sizing | **PASSED** | `authorize_account_scope` 403/forbidden enforced; WAL = `0 B` after automatic passive checkpointing over `2,600` msgs (`794,624 B` `.db`) |
| **WS-5** | Real Telegram 10-scenario parity | **QUALIFIED IN STAGING / LIVE PREREQUISITE NOTED** | **10/10** scenarios passed on isolated staging doubles + Chromium; live DC execution deferred cleanly because no separate non-production test session exists and production auth keys cannot be used concurrently |
| **WS-6** | Full backend/Rust/FE regression, `:8088` UI suites, `test_database_history`, p95 UI latency < 500 ms | **PASSED (with 2 baseline UI exceptions)** | Backend offline: **`574 passed, 3 skipped`** (`68` modules); Focused+E2E+`test_all.py`: **`28/28 passed`** (`UI p50=101.05ms, p95=112.48ms, p99=135.16ms`); Cargo: **`11/11 passed`**; FE `tsc`/`oxlint`/`vite`: **`0` errors/warnings**; `:8088` legacy UI: **`14/16 passed`** (`2` pre-existing `CinemaView.tsx` exceptions untouched by Sync v2) |
| **WS-7** | Timestamped backup/integrity/post-cutover preservation/rollback runbook + isolated dry-run | **PASSED** | Isolated dry-run `PASSED` (`164.51ms` backup, `integrity=ok`, `-OO` `/api/system/health=ok`, post-cutover pref preserved on rollback to exact fresh pre-cutover snapshot) |

---

## 2. Production Hold & Sign-Off Conditions

- **Production Files & Services Preserved:** Live `backend/data/*` (including `history.db` at `19,165,184` B) and `backend/sessions/*.session` were **not** mutated during RC2 qualification, and `tg-power-suite.service` remains held pending operator cutover.
- **Final Cutover Gate:** Follow [SYNC_V2_PRODUCTION_CUTOVER_RUNBOOK.md](file:///home/nandha/Desktop/desktop/TG_TOOL/docs/sync_v2/SYNC_V2_PRODUCTION_CUTOVER_RUNBOOK.md) using pinned commit `251150563973b4cb26addda1c762acd556150617`, confirm `/api/system/health` + `/api/sync/status`, and complete the single-client live smoke test (or validate on a separately authorized test `.session` beforehand).

---

## 3. Delivered Documentation Artifacts (`docs/sync_v2/`)
1. [SYNC_V2_RC2_RELIABILITY_AUDIT.md](file:///home/nandha/Desktop/desktop/TG_TOOL/docs/sync_v2/SYNC_V2_RC2_RELIABILITY_AUDIT.md)
2. [SYNC_V2_LIVE_MTPROTO_RESULTS.md](file:///home/nandha/Desktop/desktop/TG_TOOL/docs/sync_v2/SYNC_V2_LIVE_MTPROTO_RESULTS.md)
3. [SYNC_V2_RC2_MIGRATION_INTEGRITY.md](file:///home/nandha/Desktop/desktop/TG_TOOL/docs/sync_v2/SYNC_V2_RC2_MIGRATION_INTEGRITY.md)
4. [SYNC_V2_RC2_PERFORMANCE_RESULTS.md](file:///home/nandha/Desktop/desktop/TG_TOOL/docs/sync_v2/SYNC_V2_RC2_PERFORMANCE_RESULTS.md)
5. [SYNC_V2_PRODUCTION_CUTOVER_RUNBOOK.md](file:///home/nandha/Desktop/desktop/TG_TOOL/docs/sync_v2/SYNC_V2_PRODUCTION_CUTOVER_RUNBOOK.md)
6. [SYNC_V2_FINAL_RELEASE_DECISION.md](file:///home/nandha/Desktop/desktop/TG_TOOL/docs/sync_v2/SYNC_V2_FINAL_RELEASE_DECISION.md)
