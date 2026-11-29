"""Transactional, idempotent cache & identity migration for Sync & Messaging v2.

Features:
- Online SQLite backup snapshot before any schema or data mutation.
- Atomic `BEGIN IMMEDIATE` migration upgrading `cinema_videos_cache` schema to
  `PRIMARY KEY (user_id, account_id, chat_id)`.
- Resolves `'me'` via authorized `account_id`, merges union of valid video items across
  legacy alias rows, removes SQLi/malformed junk rows and duplicate aliases, preserves
  unambiguous metadata, and refuses to guess ambiguous bare IDs.
- Records audit ledger rows in `sync_migrations_ledger` and provides transactional
  restore rollback from the pre-migration SQLite backup.
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from telethon.tl.types import PeerChannel, PeerChat, PeerUser

from app.services.peer_identity import (
    AmbiguousPeerIdError,
    PeerResolver,
    _marked_id_from_raw,
    _safe_int,
    is_self_alias,
    peer_registry,
)

logger = logging.getLogger("sync_migration")

MIGRATION_ID_V2 = "sync_v2_identity_and_cache_unification_v1"


@dataclass
class MigrationReport:
    migration_id: str
    db_path: str
    backup_path: Optional[str]
    rows_before: int = 0
    rows_after: int = 0
    merged_groups: int = 0
    merged_source_rows: int = 0
    saved_messages_merged_rows: int = 0
    saved_messages_union_videos: int = 0
    junk_rows_removed: int = 0
    ambiguous_rows_preserved: int = 0
    empty_ambiguous_removed: int = 0
    already_canonical_rows: int = 0
    total_unique_videos_after: int = 0
    idempotent_noop: bool = False
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def load_known_peers_from_chats_cache(
    chats_cache_path: Optional[Path],
    account_id: Optional[int] = None,
) -> Dict[int, Set[int]]:
    """Builds `raw_id -> {marked_id}` map using official `utils.get_peer_id` via Peer* types."""
    known: Dict[int, Set[int]] = {}
    if account_id is not None and account_id > 0:
        known.setdefault(int(account_id), set()).add(_marked_id_from_raw(int(account_id), PeerUser))

    if not chats_cache_path or not Path(chats_cache_path).exists():
        return known

    try:
        items = json.loads(Path(chats_cache_path).read_text(encoding="utf-8"))
        if not isinstance(items, list):
            return known
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_or_marked = _safe_int(item.get("canonical_peer_id") or item.get("id"))
            if raw_or_marked is None or raw_or_marked == 0:
                continue
            ptype = str(item.get("type") or "").strip().lower()
            raw_abs = abs(raw_or_marked)
            # Strip legacy channel 100-prefix if already marked channel ID
            if raw_or_marked < -1000000000000:
                known.setdefault(abs(raw_or_marked + 1000000000000), set()).add(raw_or_marked)
                continue
            if ptype in ("channel", "supergroup"):
                known.setdefault(raw_abs, set()).add(_marked_id_from_raw(raw_abs, PeerChannel))
            elif ptype == "group":
                known.setdefault(raw_abs, set()).add(_marked_id_from_raw(raw_abs, PeerChat))
            elif ptype in ("user", "bot", "saved_messages", "contact"):
                known.setdefault(raw_abs, set()).add(_marked_id_from_raw(raw_abs, PeerUser))
    except Exception as exc:
        logger.warning(f"Failed loading known peers from {chats_cache_path}: {exc}")
    return known


def create_online_backup(db_path: Path, backup_dir: Optional[Path] = None) -> Path:
    """Creates a consistent online SQLite snapshot using `Connection.backup()`."""
    src_path = Path(db_path)
    if not src_path.exists():
        raise FileNotFoundError(f"Database not found for backup: {src_path}")
    target_dir = backup_dir or (src_path.parent / "backups")
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dst_path = target_dir / f"{src_path.stem}_pre_sync_v2_{stamp}.db"
    src_conn = sqlite3.connect(str(src_path), timeout=15.0)
    dst_conn = sqlite3.connect(str(dst_path), timeout=15.0)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    return dst_path


def rollback_from_backup(db_path: Path, backup_path: Path) -> None:
    """Restores a SQLite database atomically from backup via `Connection.backup()`."""
    bkp = Path(backup_path)
    if not bkp.exists():
        raise FileNotFoundError(f"Backup file does not exist: {bkp}")
    src_conn = sqlite3.connect(str(bkp), timeout=15.0)
    dst_conn = sqlite3.connect(str(db_path), timeout=15.0)
    try:
        src_conn.backup(dst_conn)
        dst_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    finally:
        dst_conn.close()
        src_conn.close()


def _video_metadata_score(video: Dict[str, Any], row_updated_at: float) -> Tuple[int, float]:
    """Scores metadata completeness so union merges retain the richest record for any message ID."""
    score = 0
    if video.get("duration") not in (None, 0, "0", ""):
        score += 4
    if video.get("thumb_url") or video.get("thumbnail_url"):
        score += 2
    if video.get("title") or video.get("name"):
        score += 2
    if video.get("file_size") or video.get("size"):
        score += 1
    if video.get("mime_type"):
        score += 1
    if video.get("caption"):
        score += 1
    return score, float(row_updated_at or 0.0)


def _merge_video_lists(rows_data: List[Tuple[List[Dict[str, Any]], float, str]]) -> List[Dict[str, Any]]:
    """Computes the deduplicated union of valid video items keyed by integer message ID."""
    by_msg_id: Dict[int, Tuple[Dict[str, Any], Tuple[int, float]]] = {}
    for videos, updated_at, canon_peer_id in rows_data:
        if not isinstance(videos, list):
            continue
        for item in videos:
            if not isinstance(item, dict):
                continue
            mid = _safe_int(item.get("id") or item.get("message_id"))
            if mid is None or mid <= 0:
                continue
            candidate = dict(item)
            candidate["id"] = mid
            # Update canonical chat reference inside metadata without stripping existing keys
            if canon_peer_id:
                candidate["chat_id"] = canon_peer_id
            rank = _video_metadata_score(candidate, updated_at)
            existing = by_msg_id.get(mid)
            if existing is None or rank > existing[1]:
                merged_item = dict(existing[0]) if existing else {}
                merged_item.update({k: v for k, v in candidate.items() if v is not None or k not in merged_item})
                by_msg_id[mid] = (merged_item, rank)

    result = [pair[0] for pair in by_msg_id.values()]
    result.sort(key=lambda x: int(x.get("id", 0)), reverse=True)
    return result


def _infer_sibling_known_peers(
    rows: List[sqlite3.Row],
    account_id: Optional[int],
    base_known: Dict[int, Set[int]],
) -> Dict[int, Set[int]]:
    """Safely promotes explicit `-100<raw>` marked sibling entries into `known_peers`."""
    inferred: Dict[int, Set[int]] = {k: set(v) for k, v in base_known.items()}
    for row in rows:
        cid = str(row["chat_id"]).strip()
        val = _safe_int(cid)
        if val is None or val >= -1000000000000:
            continue
        raw_abs = abs(val + 1000000000000)
        if account_id is not None and raw_abs == account_id:
            # Explicit self account ID must never be confused with a `-100{self_id}` artifact
            continue
        inferred.setdefault(raw_abs, set()).add(val)
    return inferred


def _ensure_v2_cache_schema(conn: sqlite3.Connection, target_account_id: str) -> None:
    """Upgrades `cinema_videos_cache` schema in-place inside an open transaction if `account_id` is absent."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cinema_videos_cache (
            user_id TEXT NOT NULL DEFAULT 'default',
            account_id TEXT NOT NULL DEFAULT 'default',
            chat_id TEXT NOT NULL,
            videos_json TEXT NOT NULL,
            video_count INTEGER NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (user_id, account_id, chat_id)
        );
        """
    )
    cols = {row[1] for row in conn.execute("PRAGMA table_info(cinema_videos_cache)").fetchall()}
    if "account_id" not in cols:
        conn.execute("ALTER TABLE cinema_videos_cache RENAME TO cinema_videos_cache_pre_sync_v2")
        conn.execute(
            """
            CREATE TABLE cinema_videos_cache (
                user_id TEXT NOT NULL DEFAULT 'default',
                account_id TEXT NOT NULL DEFAULT 'default',
                chat_id TEXT NOT NULL,
                videos_json TEXT NOT NULL,
                video_count INTEGER NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (user_id, account_id, chat_id)
            );
            """
        )
        conn.execute(
            """
            INSERT INTO cinema_videos_cache (user_id, account_id, chat_id, videos_json, video_count, updated_at)
            SELECT user_id, ?, chat_id, videos_json, video_count, updated_at
            FROM cinema_videos_cache_pre_sync_v2
            """,
            (target_account_id,),
        )
        conn.execute("DROP TABLE cinema_videos_cache_pre_sync_v2")

    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_cinema_cache_tenant_account
        ON cinema_videos_cache (user_id, account_id, chat_id);
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sync_migrations_ledger (
            migration_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            backup_path TEXT,
            stats_json TEXT,
            started_at REAL NOT NULL,
            completed_at REAL
        );
        """
    )


def migrate_cinema_cache(
    db_path: Path,
    *,
    account_id: Optional[int] = None,
    default_tenant_id: str = "default",
    known_peers: Optional[Dict[int, Set[int]]] = None,
    chats_cache_path: Optional[Path] = None,
    create_backup: bool = True,
    backup_dir: Optional[Path] = None,
    inject_failure_before_commit: bool = False,
) -> MigrationReport:
    """Runs an atomic, idempotent migration of `cinema_videos_cache` keys and video unions."""
    db_file = Path(db_path)
    backup_path: Optional[Path] = None
    if create_backup and db_file.exists():
        backup_path = create_online_backup(db_file, backup_dir=backup_dir)

    report = MigrationReport(
        migration_id=MIGRATION_ID_V2,
        db_path=str(db_file),
        backup_path=str(backup_path) if backup_path else None,
    )

    merged_known = load_known_peers_from_chats_cache(chats_cache_path, account_id=account_id)
    if known_peers:
        for raw, marked_set in known_peers.items():
            merged_known.setdefault(int(raw), set()).update(int(m) for m in marked_set)

    target_acc_str = str(account_id) if (account_id is not None and account_id > 0) else "default"
    resolver = PeerResolver(peer_registry)

    conn = sqlite3.connect(str(db_file), timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    started_at = time.time()
    try:
        conn.execute("PRAGMA busy_timeout=15000;")
        conn.execute("BEGIN IMMEDIATE;")
        _ensure_v2_cache_schema(conn, target_acc_str)

        rows = conn.execute(
            "SELECT user_id, account_id, chat_id, videos_json, video_count, updated_at FROM cinema_videos_cache"
        ).fetchall()
        report.rows_before = len(rows)

        resolved_known = _infer_sibling_known_peers(rows, account_id=account_id, base_known=merged_known)

        # Group rows by `(tenant_id, scoped_account_id, canonical_peer_id)`
        grouped: Dict[Tuple[str, str, str], List[Tuple[str, str, List[Dict[str, Any]], float, int]]] = {}
        delete_keys: List[Tuple[str, str, str]] = []

        for row in rows:
            tenant = str(row["user_id"] or default_tenant_id).strip() or default_tenant_id
            row_acc = str(row["account_id"] or "").strip()
            effective_acc = row_acc if (row_acc and row_acc != "default") else target_acc_str
            acc_int = _safe_int(effective_acc)
            raw_cid = str(row["chat_id"]).strip()

            try:
                videos = json.loads(row["videos_json"] or "[]")
                if not isinstance(videos, list):
                    videos = []
            except Exception:
                videos = []

            updated_at = float(row["updated_at"] or 0.0)
            vcnt = int(row["video_count"] or len(videos))

            # Identify SQLi / malformed keys early and purge them safely
            try:
                resolved = resolver.resolve_storage_key_sync(
                    raw_cid,
                    tenant_id=tenant,
                    account_id=acc_int,
                    known_peers=resolved_known,
                    reject_ambiguous=True,
                )
            except AmbiguousPeerIdError:
                if vcnt == 0 and not videos:
                    delete_keys.append((tenant, row_acc or "default", raw_cid))
                    report.empty_ambiguous_removed += 1
                else:
                    report.ambiguous_rows_preserved += 1
                    report.warnings.append(f"Preserved ambiguous non-empty key ({tenant}, {effective_acc}, {raw_cid!r}) with {vcnt} videos")
                    grouped.setdefault((tenant, effective_acc, raw_cid), []).append((row_acc or "default", raw_cid, videos, updated_at, vcnt))
                continue
            except ValueError:
                delete_keys.append((tenant, row_acc or "default", raw_cid))
                report.junk_rows_removed += 1
                continue

            canon_cid = resolved.canonical_peer_id
            target_acc = effective_acc
            if resolved.is_saved_messages and resolved.account_id:
                target_acc = str(resolved.account_id)
            grouped.setdefault((tenant, target_acc, canon_cid), []).append((row_acc or "default", raw_cid, videos, updated_at, vcnt))

        # Apply coalesced writes inside the same atomic transaction
        if inject_failure_before_commit:
            raise RuntimeError("Injected failure before migration commit (rollback verification)")

        for d_uid, d_acc, d_cid in delete_keys:
            conn.execute(
                "DELETE FROM cinema_videos_cache WHERE user_id = ? AND account_id = ? AND chat_id = ?",
                (d_uid, d_acc, d_cid),
            )

        changed_any = bool(delete_keys)
        total_unique = 0

        for (tenant, target_acc, canon_cid), entries in grouped.items():
            merged_videos = _merge_video_lists([(e[2], e[3], canon_cid) for e in entries])
            total_unique += len(merged_videos)

            if len(entries) == 1 and entries[0][0] == target_acc and entries[0][1] == canon_cid and entries[0][4] == len(merged_videos):
                report.already_canonical_rows += 1
                continue

            if len(entries) > 1:
                report.merged_groups += 1
                report.merged_source_rows += len(entries)
            changed_any = True
            max_updated = max(e[3] for e in entries)

            if account_id is not None and canon_cid == str(account_id):
                report.saved_messages_merged_rows = len(entries)
                report.saved_messages_union_videos = len(merged_videos)

            for orig_acc, orig_raw_cid, _, _, _ in entries:
                conn.execute(
                    "DELETE FROM cinema_videos_cache WHERE user_id = ? AND account_id = ? AND chat_id = ?",
                    (tenant, orig_acc, orig_raw_cid),
                )

            conn.execute(
                """
                INSERT INTO cinema_videos_cache (user_id, account_id, chat_id, videos_json, video_count, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, account_id, chat_id) DO UPDATE SET
                    videos_json = excluded.videos_json,
                    video_count = excluded.video_count,
                    updated_at = excluded.updated_at
                """,
                (tenant, target_acc, canon_cid, json.dumps(merged_videos), len(merged_videos), max_updated),
            )

        report.rows_after = int(conn.execute("SELECT COUNT(*) FROM cinema_videos_cache").fetchone()[0])
        report.total_unique_videos_after = total_unique
        report.idempotent_noop = not changed_any

        conn.execute(
            """
            INSERT INTO sync_migrations_ledger (migration_id, status, backup_path, stats_json, started_at, completed_at)
            VALUES (?, 'completed', ?, ?, ?, ?)
            ON CONFLICT(migration_id) DO UPDATE SET
                status='completed',
                backup_path=COALESCE(excluded.backup_path, sync_migrations_ledger.backup_path),
                stats_json=excluded.stats_json,
                completed_at=excluded.completed_at
            """,
            (
                MIGRATION_ID_V2,
                report.backup_path,
                json.dumps(report.to_dict()),
                started_at,
                time.time(),
            ),
        )
        conn.execute("COMMIT;")
        return report
    except Exception:
        try:
            conn.execute("ROLLBACK;")
        except Exception:
            pass
        raise
    finally:
        conn.close()
