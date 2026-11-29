# Sync & Messaging v2 (RC2) — Database & Migration Integrity Report (WS-2)

**Migration Engine:** [sync_migration.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/sync_migration.py) (`MIGRATION_ID_V2 = "sync_v2_identity_and_cache_unification_v1"`)  
**CLI Resolution Behavior:** `python -m app.services.sync_migration` prints `RESOLVED_DB_PATH=<abs_path>` (`default=app.config.DB_PATH`, i.e., `backend/data/history.db`, or `--db-path <override>`).

---

## 1. Forensic Proof on Saved Messages & Session Provenance

Read-only inspection (`mode=ro`) of `backend/data/backups/pre_sync_v2_20261129_230528/history.db` paired with a copied read-only snapshot of `backend/sessions/tg_suite_user_session.session` established:
- **Session Owner Identity (`version=7` Telethon SQLite session):** Account **`6161427514`** (`Nandha`, `@myself_nandha`, DC `5`), resolving **`516`** stored entities directly via official Telethon marked peer IDs.
- **Four Saved Messages Legacy Aliases Proven Identical Account:**
  - Keys `'me'` (`308` videos), `'6161427514'` (`288` videos), `'-6161427514'` (`257` videos), and `'-1006161427514'` (`257` videos) all reside under `user_id = 'default'`.
  - Pairwise overlap across overlapping message IDs (`288`, `235`, `257`) shows **100% identical `(filename, file_size)` provenance** and forms a clean union of **`330`** unique videos under canonical key `('default', '6161427514', '6161427514')`.
- **Session-Assisted Disambiguation:** Passing `--session-path <copied_ro_session>` resolved `2` additional bare legacy keys from the historical backup (`2212203272 -> -1002212203272`, `2561857974 -> -1002561857974`), and rejects mismatched `--account-id` vs session owner ID.

---

## 2. Quarantine Isolation & Multi-Tenant Protection Fixes (RC2)

Compared against RC1:
1. **`cinema_videos_legacy_quarantine` Isolation:** Instead of leaving unconfirmable legacy bare keys inside canonical `cinema_videos_cache`, `migrate_cinema_cache()` moves non-empty unresolved keys into `cinema_videos_legacy_quarantine` (`PRIMARY KEY (user_id, account_id, chat_id)` with `reason` and `quarantined_at`). Canonical `cinema_videos_cache` now contains **zero** ambiguous bare IDs (`in_canon == 0` for every quarantined key in `test_ws2`).
2. **Unmapped Multi-Tenant Isolation Fix:** Verified `_ensure_v2_cache_schema()` and `migrate_cinema_cache()` only scope `account_id` to `tenant == default_tenant_id` (or explicit `tenant_account_map`). Non-default tenants (e.g. `'tenant_other'`) retain `account_id = 'default'`, and any `'me'` alias for an unmapped tenant is quarantined under `reason = 'unresolved_self_alias_missing_account_id'` rather than being dropped as junk or assigned to `6161427514`.

---

## 3. Measured Migration Verification on Live `history.db` Snapshot Copy

Live `backend/data/history.db` (`19,165,184` bytes, `255` legacy rows; still unmigrated prior to operator cutover) was copied via read-only `sqlite3.backup()` to an isolated temp directory alongside copied `tg_suite_user_session.session` and live `chats_cache.json` (`1,040` B), and migrated cleanly via CLI:

| Metric | Live Copy Run 1 | Live Copy Run 2 (Idempotency) | Historical Backup Copy (`pre_sync_v2_20261129_230528`) |
| --- | --- | --- | --- |
| `rows_before` | `255` | `121` | `255` |
| `rows_after` (canonical `cinema_videos_cache`) | `121` | `121` | `121` |
| `merged_groups` / `merged_source_rows` | `55` / `166` | `0` / `0` | `55` / `166` |
| `saved_messages_merged_rows` / `union_videos` | `4` / `330` | `0` / `0` | `4` / `330` |
| `junk_rows_removed` (SQLi strings) | `2` (`' OR '1'='1`, `'; DROP TABLE...`) | `0` | `2` |
| `empty_ambiguous_removed` (`video_count=0`) | `5` | `0` | `5` |
| `quarantined_total_rows` / `quarantined_total_videos` | `16` / `910` | `16` / `910` | `16` / `910` |
| `session_resolved_peers` | `516` | `516` | `516` |
| `@fdm_lap_forward_bot` (`255` videos) | Preserved (`255` videos intact) | Preserved | Preserved |
| `total_unique_videos_after` (canonical) | `6,985` | `6,985` | `6,984` |
| `idempotent_noop` | `false` | `true` | `false` |

### Atomic Rollback Verification (`--rollback-from`)
Running `python -m app.services.sync_migration --db-path <copy> --rollback-from <backup>` exited `rc=0`, passing `PRAGMA integrity_check == ok` and restoring all **`255`** original rows and **`308`** `'me'` row entries verbatim.
