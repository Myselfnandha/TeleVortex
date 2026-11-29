# Sync & Messaging v2 — Database & Identity Migration Report

**Migration Implementation:** [sync_migration.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/sync_migration.py) (`MIGRATION_ID_V2 = "sync_v2_identity_and_cache_unification_v1"`)  
**Schema Manager:** [history.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/routes/history.py) & [sync_journal.py](file:///home/nandha/Desktop/desktop/TG_TOOL/backend/app/services/sync_journal.py)  
**Pre-Migration Production Snapshot (Untouched Live Files Preserved):** `backend/data/backups/pre_sync_v2_20261129_230528/`

## 1. Pre-Migration Baseline Snapshot Inventory

Before modifying code or schemas, online SQLite backups (`sqlite3.Connection.backup()`) and configuration snapshots were captured into `backend/data/backups/pre_sync_v2_20261129_230528/`:
- `history.db`: `17,743,872` bytes (`cinema_videos_cache`: `255` rows; `upload_history`: `2` rows; `app_settings`: `4` rows).
- `chats_cache.json`: `93,318` bytes (`370` cached dialogs).
- `tg_power_suite.db`: `110,592` bytes.
- `tg_power_suite_v3.db`: `262,144` bytes.

## 2. Schema Changes Implemented

1. **`cinema_videos_cache` (in `history.db`)**:
   - Upgraded composite primary key from `(user_id, chat_id)` to `(user_id, account_id, chat_id)` to isolate cached Cinema catalogs by tenant AND Telegram account.
   - `history.init_db()` automatically upgrades legacy schemas missing `user_id` or `account_id`.
2. **Sync v2 WAL Journal & Watermark Tables (in `DB_PATH`)**:
   - `sync_event_journal`: `(seq PK AUTOINCREMENT, event_id UNIQUE, tenant_id, account_id, event_name, canonical_peer_id, revision, payload_json, created_at)` indexed on `(tenant_id, account_id, seq)`.
   - `sync_journal_meta`: `(tenant_id, account_id)` PK tracking `purged_before_seq` for cursor expiration.
   - `sync_msg_peer_index`: `(tenant_id, account_id, msg_id, canonical_peer_id)` PK with `is_channel` flag and lookup index for incomplete deletion attribution.
   - `sync_peer_watermarks`: `(tenant_id, account_id, canonical_peer_id)` PK storing `highest_observed_id`, `reconciled_boundary_id`, `next_reconcile_cursor`, `unread_count`, `read_inbox_max_id`, `read_outbox_max_id`, and `revision`.
3. **Migration Audit Ledger (`sync_migrations_ledger`)**:
   - Tracks `migration_id`, `applied_at`, and JSON `details_json` atomically inside the migration transaction.

## 3. Verification on Isolated Copy of Production `history.db` Backup

Live `backend/data/history.db` was **not mutated** (per production deployment hold). Migration verification ran against isolated temporary copies of `backend/data/backups/pre_sync_v2_20261129_230528/history.db` with `chats_cache.json` (`370` known peers) and authorized account `6161427514`:

| Metric | Run 1 (Fresh Migration) | Run 2 (Idempotency Check) | Post-Rollback Restore |
| --- | --- | --- | --- |
| `rows_before` | `255` | `137` | `137` |
| `rows_after` | `137` | `137` | `255` |
| `merged_groups` | `55` | `0` | — |
| `merged_source_rows` | `166` | `0` | — |
| `saved_messages_merged_rows` | `4` (`me`, `6161427514`, `-6161427514`, `-1006161427514`) | `0` | — |
| `saved_messages_union_videos` | `330` unique videos | `0` | — |
| `junk_rows_removed` | `2` malformed/SQLi test keys | `0` | — |
| `empty_ambiguous_removed` | `5` empty bare keys | `0` | — |
| `ambiguous_rows_preserved` | `18` non-empty unconfirmable bare keys | `18` | — |
| `already_canonical_rows` | `38` | `137` | — |
| `total_unique_videos_after` | `7,894` | `7,894` | — |
| `idempotent_noop` | `false` | `true` | — |

### Failure Injection & Rollback Safety
- Executed inside `BEGIN IMMEDIATE` transaction; simulated mid-migration failure (`inject_failure_before_commit=True` in `test_phase1_migration_on_real_backup_copy_idempotency_and_rollback`) rolled back cleanly with zero partial schema or row mutation (`255` rows untouched).
- `rollback_from_backup(dst_db, backup_path)` uses SQLite's online `Connection.backup()` API and verified full restoration of all `255` original rows on teardown.
- **Safe Non-Guessing Policy:** `18` legacy bare positive chat IDs whose `videos_json` contained cached entries (`1` to `289` videos each) and were absent from the `370`-item `chats_cache.json` dialog snapshot were intentionally preserved in place under warning rather than guessed as `PeerUser` or `PeerChannel`.
