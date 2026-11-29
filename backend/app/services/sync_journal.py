"""Persistent bounded event journal, message-to-peer index, and reconciliation watermarks (Sync v2).

All records are stored in SQLite (WAL mode) at dynamic `app.config.DB_PATH` and scoped strictly by
`(tenant_id, account_id)` so multi-tenant users and multiple Telegram accounts never collide or leak.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import time
import uuid
from typing import Any, AsyncIterator, Dict, Iterable, List, Optional, Set, Tuple

import aiosqlite
import app.config as app_config

logger = logging.getLogger("sync_journal")

PROTOCOL_VERSION = 2
MAX_JOURNAL_EVENTS_PER_SCOPE = 2000
JOURNAL_TTL_SECONDS = 86400.0
MAX_MSG_INDEX_PER_SCOPE = 50000


class SyncJournal:
    """Bounded persistent journal and watermark store for Sync & Messaging v2."""

    def __init__(
        self,
        *,
        max_events_per_scope: int = MAX_JOURNAL_EVENTS_PER_SCOPE,
        ttl_seconds: float = JOURNAL_TTL_SECONDS,
        max_index_per_scope: int = MAX_MSG_INDEX_PER_SCOPE,
    ):
        self.max_events_per_scope = max_events_per_scope
        self.ttl_seconds = ttl_seconds
        self.max_index_per_scope = max_index_per_scope
        self._lock = asyncio.Lock()
        self._initialized_path: Optional[str] = None
        # In-memory fast duplicate guard for `(tenant_id, account_id, event_id)`
        self._recent_event_ids: Set[str] = set()
        self._scope_event_counts: Dict[Tuple[str, str], int] = {}
        self._write_ops_count: int = 0

    def _db_path(self) -> str:
        return str(app_config.DB_PATH)

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        async with aiosqlite.connect(self._db_path(), timeout=10.0) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA synchronous=NORMAL;")
            await db.execute("PRAGMA busy_timeout=10000;")
            yield db

    async def ensure_initialized(self) -> None:
        db_path = self._db_path()
        if self._initialized_path == db_path:
            return
        async with self._lock:
            if self._initialized_path == self._db_path():
                return
            self._scope_event_counts.clear()
            async with self._connect() as db:
                await db.execute("PRAGMA journal_mode=WAL;")
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sync_event_journal (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_id TEXT NOT NULL UNIQUE,
                        tenant_id TEXT NOT NULL,
                        account_id TEXT NOT NULL,
                        event_name TEXT NOT NULL,
                        canonical_peer_id TEXT NOT NULL,
                        revision INTEGER NOT NULL,
                        payload_json TEXT NOT NULL,
                        created_at REAL NOT NULL
                    );
                    """
                )
                await db.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_sync_journal_scope_seq
                    ON sync_event_journal (tenant_id, account_id, seq);
                    """
                )
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sync_journal_meta (
                        tenant_id TEXT NOT NULL,
                        account_id TEXT NOT NULL,
                        purged_before_seq INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (tenant_id, account_id)
                    );
                    """
                )
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sync_msg_peer_index (
                        tenant_id TEXT NOT NULL,
                        account_id TEXT NOT NULL,
                        msg_id INTEGER NOT NULL,
                        canonical_peer_id TEXT NOT NULL,
                        is_channel INTEGER NOT NULL DEFAULT 0,
                        updated_at REAL NOT NULL,
                        PRIMARY KEY (tenant_id, account_id, msg_id, canonical_peer_id)
                    );
                    """
                )
                await db.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_sync_msg_peer_lookup
                    ON sync_msg_peer_index (tenant_id, account_id, msg_id, is_channel);
                    """
                )
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sync_peer_watermarks (
                        tenant_id TEXT NOT NULL,
                        account_id TEXT NOT NULL,
                        canonical_peer_id TEXT NOT NULL,
                        highest_observed_id INTEGER NOT NULL DEFAULT 0,
                        reconciled_boundary_id INTEGER NOT NULL DEFAULT 0,
                        next_reconcile_cursor INTEGER NOT NULL DEFAULT 0,
                        unread_count INTEGER NOT NULL DEFAULT 0,
                        read_inbox_max_id INTEGER NOT NULL DEFAULT 0,
                        read_outbox_max_id INTEGER NOT NULL DEFAULT 0,
                        revision INTEGER NOT NULL DEFAULT 0,
                        updated_at REAL NOT NULL,
                        PRIMARY KEY (tenant_id, account_id, canonical_peer_id)
                    );
                    """
                )
                await db.commit()
            self._initialized_path = db_path

    async def next_peer_revision(self, tenant_id: str, account_id: str, canonical_peer_id: str) -> int:
        await self.ensure_initialized()
        tid = str(tenant_id or "default")
        aid = str(account_id or "default")
        cid = str(canonical_peer_id)
        now = time.time()
        async with self._lock:
            async with self._connect() as db:
                await db.execute(
                    """
                    INSERT INTO sync_peer_watermarks (
                        tenant_id, account_id, canonical_peer_id, revision, updated_at
                    ) VALUES (?, ?, ?, 1, ?)
                    ON CONFLICT(tenant_id, account_id, canonical_peer_id) DO UPDATE SET
                        revision = sync_peer_watermarks.revision + 1,
                        updated_at = excluded.updated_at
                    """,
                    (tid, aid, cid, now),
                )
                row = await (
                    await db.execute(
                        "SELECT revision FROM sync_peer_watermarks WHERE tenant_id = ? AND account_id = ? AND canonical_peer_id = ?",
                        (tid, aid, cid),
                    )
                ).fetchone()
                await db.commit()
                return int(row["revision"]) if row else 1

    async def record_event(
        self,
        *,
        tenant_id: str,
        account_id: str,
        event_name: str,
        canonical_peer_id: str,
        payload: Dict[str, Any],
        revision: Optional[int] = None,
        event_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Persists a versioned Sync v2 event to the bounded journal and returns its enriched payload.

        Returns `None` if `event_id` was already recorded (duplicate suppression).
        """
        await self.ensure_initialized()
        tid = str(tenant_id or "default")
        aid = str(account_id or "default")
        cid = str(canonical_peer_id)
        eid = event_id or f"ev_{uuid.uuid4().hex}"
        dedup_key = f"{tid}:{aid}:{eid}"
        if dedup_key in self._recent_event_ids:
            return None

        now = time.time()
        rev = int(revision) if revision is not None else await self.next_peer_revision(tid, aid, cid)

        async with self._lock:
            if dedup_key in self._recent_event_ids:
                return None
            async with self._connect() as db:
                try:
                    enriched = {
                        **payload,
                        "version": PROTOCOL_VERSION,
                        "event_id": eid,
                        "rev": rev,
                        "tenant_id": tid,
                        "account_id": aid,
                        "canonical_peer_id": cid,
                        "ts": round(now, 3),
                    }
                    cur = await db.execute(
                        """
                        INSERT OR IGNORE INTO sync_event_journal (
                            event_id, tenant_id, account_id, event_name, canonical_peer_id, revision, payload_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (eid, tid, aid, event_name, cid, rev, json.dumps(enriched), now),
                    )
                    if cur.rowcount == 0:
                        return None
                    seq = int(cur.lastrowid)
                    enriched["seq"] = seq
                    await self._maybe_prune_scope_locked(db, tid, aid, now, added=1)
                    await db.commit()
                    self._write_ops_count += 1
                    if len(self._recent_event_ids) > 10000:
                        self._recent_event_ids.clear()
                    self._recent_event_ids.add(dedup_key)
                    return enriched
                except Exception as exc:
                    logger.warning(f"Failed journaling {event_name} ({tid}/{aid}/{cid}): {exc}")
                    return None

    async def _maybe_prune_scope_locked(
        self, db: aiosqlite.Connection, tid: str, aid: str, now: float, *, added: int = 1
    ) -> None:
        scope = (tid, aid)
        cached_cnt = self._scope_event_counts.get(scope)
        if cached_cnt is None:
            row = await (
                await db.execute(
                    "SELECT COUNT(*) AS cnt FROM sync_event_journal WHERE tenant_id = ? AND account_id = ?",
                    (tid, aid),
                )
            ).fetchone()
            cached_cnt = int(row["cnt"]) if row else 0
        else:
            cached_cnt += added
        self._scope_event_counts[scope] = cached_cnt
        if cached_cnt > self.max_events_per_scope or (self._write_ops_count % 50 == 0):
            await self._prune_scope_locked(db, tid, aid, now)
            self._scope_event_counts[scope] = min(cached_cnt, self.max_events_per_scope)

    async def _prune_scope_locked(self, db: aiosqlite.Connection, tid: str, aid: str, now: float) -> None:
        cutoff = now - self.ttl_seconds
        expired = await (
            await db.execute(
                "SELECT MAX(seq) AS max_seq FROM sync_event_journal WHERE tenant_id = ? AND account_id = ? AND created_at < ?",
                (tid, aid, cutoff),
            )
        ).fetchone()
        max_expired_seq = int(expired["max_seq"]) if expired and expired["max_seq"] is not None else 0
        if max_expired_seq > 0:
            await db.execute(
                "DELETE FROM sync_event_journal WHERE tenant_id = ? AND account_id = ? AND seq <= ?",
                (tid, aid, max_expired_seq),
            )

        cnt_row = await (
            await db.execute(
                "SELECT COUNT(*) AS cnt FROM sync_event_journal WHERE tenant_id = ? AND account_id = ?",
                (tid, aid),
            )
        ).fetchone()
        cnt = int(cnt_row["cnt"]) if cnt_row else 0
        max_count_pruned_seq = 0
        if cnt > self.max_events_per_scope:
            excess = cnt - self.max_events_per_scope
            bound_row = await (
                await db.execute(
                    """
                    SELECT MAX(seq) AS bound_seq FROM (
                        SELECT seq FROM sync_event_journal
                        WHERE tenant_id = ? AND account_id = ?
                        ORDER BY seq ASC LIMIT ?
                    )
                    """,
                    (tid, aid, excess),
                )
            ).fetchone()
            if bound_row and bound_row["bound_seq"] is not None:
                max_count_pruned_seq = int(bound_row["bound_seq"])
                await db.execute(
                    "DELETE FROM sync_event_journal WHERE tenant_id = ? AND account_id = ? AND seq <= ?",
                    (tid, aid, max_count_pruned_seq),
                )

        purged_hi = max(max_expired_seq, max_count_pruned_seq)
        if purged_hi > 0:
            await db.execute(
                """
                INSERT INTO sync_journal_meta (tenant_id, account_id, purged_before_seq)
                VALUES (?, ?, ?)
                ON CONFLICT(tenant_id, account_id) DO UPDATE SET
                    purged_before_seq = MAX(sync_journal_meta.purged_before_seq, excluded.purged_before_seq)
                """,
                (tid, aid, purged_hi),
            )

    async def replay_since(
        self,
        *,
        tenant_id: str,
        account_id: str,
        since_seq: int,
        limit: int = 500,
    ) -> Dict[str, Any]:
        """Replays journaled events strictly greater than `since_seq` for one `(tenant, account)` scope."""
        await self.ensure_initialized()
        tid = str(tenant_id or "default")
        aid = str(account_id or "default")
        async with self._connect() as db:
            meta_row = await (
                await db.execute(
                    "SELECT purged_before_seq FROM sync_journal_meta WHERE tenant_id = ? AND account_id = ?",
                    (tid, aid),
                )
            ).fetchone()
            purged_before = int(meta_row["purged_before_seq"]) if meta_row else 0

            range_row = await (
                await db.execute(
                    "SELECT MIN(seq) AS min_seq, MAX(seq) AS max_seq FROM sync_event_journal WHERE tenant_id = ? AND account_id = ?",
                    (tid, aid),
                )
            ).fetchone()
            latest_seq = int(range_row["max_seq"]) if range_row and range_row["max_seq"] is not None else 0

            # If client cursor precedes retained journal boundary or exceeds server epoch, require full reconciliation
            if since_seq < purged_before:
                return {
                    "version": PROTOCOL_VERSION,
                    "reconcile_required": True,
                    "reason": "cursor_expired",
                    "purged_before_seq": purged_before,
                    "latest_seq": latest_seq,
                    "events": [],
                }
            if since_seq > max(latest_seq, purged_before):
                return {
                    "version": PROTOCOL_VERSION,
                    "reconcile_required": True,
                    "reason": "cursor_ahead_of_server",
                    "purged_before_seq": purged_before,
                    "latest_seq": latest_seq,
                    "events": [],
                }

            rows = await (
                await db.execute(
                    """
                    SELECT seq, event_name, payload_json
                    FROM sync_event_journal
                    WHERE tenant_id = ? AND account_id = ? AND seq > ?
                    ORDER BY seq ASC
                    LIMIT ?
                    """,
                    (tid, aid, int(since_seq), max(1, min(int(limit), 2000)) + 1),
                )
            ).fetchall()

            has_more = len(rows) > limit
            slice_rows = rows[:limit]
            events = []
            for r in slice_rows:
                try:
                    ev = json.loads(r["payload_json"])
                except Exception:
                    continue
                ev["event_name"] = r["event_name"]
                ev["seq"] = int(r["seq"])
                events.append(ev)

            return {
                "version": PROTOCOL_VERSION,
                "reconcile_required": False,
                "purged_before_seq": purged_before,
                "latest_seq": latest_seq,
                "has_more": has_more,
                "events": events,
            }

    async def index_messages_batch(
        self,
        entries: Iterable[Tuple[str, str, int, str, bool]],
    ) -> int:
        """Indexes `(tenant_id, account_id, msg_id, canonical_peer_id, is_channel)` mappings for delete attribution."""
        batch = [
            (str(tid or "default"), str(aid or "default"), int(mid), str(cid), 1 if is_ch else 0, time.time())
            for tid, aid, mid, cid, is_ch in entries
            if mid is not None and int(mid) > 0 and cid
        ]
        if not batch:
            return 0
        await self.ensure_initialized()
        async with self._lock:
            async with self._connect() as db:
                await db.executemany(
                    """
                    INSERT INTO sync_msg_peer_index (
                        tenant_id, account_id, msg_id, canonical_peer_id, is_channel, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(tenant_id, account_id, msg_id, canonical_peer_id) DO UPDATE SET
                        updated_at = excluded.updated_at
                    """,
                    batch,
                )
                # Bounded LRU trim per touched scope when huge
                seen_scopes = {(b[0], b[1]) for b in batch}
                for tid, aid in seen_scopes:
                    cnt_row = await (
                        await db.execute(
                            "SELECT COUNT(*) AS cnt FROM sync_msg_peer_index WHERE tenant_id = ? AND account_id = ?",
                            (tid, aid),
                        )
                    ).fetchone()
                    cnt = int(cnt_row["cnt"]) if cnt_row else 0
                    if cnt > self.max_index_per_scope:
                        trim = cnt - self.max_index_per_scope
                        await db.execute(
                            """
                            DELETE FROM sync_msg_peer_index
                            WHERE rowid IN (
                                SELECT rowid FROM sync_msg_peer_index
                                WHERE tenant_id = ? AND account_id = ?
                                ORDER BY updated_at ASC LIMIT ?
                            )
                            """,
                            (tid, aid, trim),
                        )
                await db.commit()
                self._write_ops_count += 1
        return len(batch)

    async def resolve_deleted_peers(
        self,
        *,
        tenant_id: str,
        account_id: str,
        msg_ids: Iterable[int],
        explicit_peer_id: Optional[str] = None,
    ) -> Tuple[Dict[str, List[int]], List[int]]:
        """Maps deleted `msg_ids` to `{canonical_peer_id: [ids...]}` plus `unattributed_ids`."""
        ids = [int(mid) for mid in msg_ids if mid is not None]
        if not ids:
            return {}, []
        if explicit_peer_id:
            return {str(explicit_peer_id): ids}, []

        await self.ensure_initialized()
        tid = str(tenant_id or "default")
        aid = str(account_id or "default")
        grouped: Dict[str, List[int]] = {}
        attributed: Set[int] = set()

        async with self._connect() as db:
            placeholders = ",".join("?" for _ in ids)
            rows = await (
                await db.execute(
                    f"""
                    SELECT msg_id, canonical_peer_id
                    FROM sync_msg_peer_index
                    WHERE tenant_id = ? AND account_id = ? AND is_channel = 0 AND msg_id IN ({placeholders})
                    """,
                    [tid, aid, *ids],
                )
            ).fetchall()
            for r in rows:
                mid = int(r["msg_id"])
                cid = str(r["canonical_peer_id"])
                grouped.setdefault(cid, []).append(mid)
                attributed.add(mid)

        unattributed = [mid for mid in ids if mid not in attributed]
        return grouped, unattributed

    async def get_watermarks(self, tenant_id: str, account_id: str, canonical_peer_id: str) -> Dict[str, Any]:
        await self.ensure_initialized()
        tid = str(tenant_id or "default")
        aid = str(account_id or "default")
        cid = str(canonical_peer_id)
        async with self._connect() as db:
            row = await (
                await db.execute(
                    "SELECT * FROM sync_peer_watermarks WHERE tenant_id = ? AND account_id = ? AND canonical_peer_id = ?",
                    (tid, aid, cid),
                )
            ).fetchone()
            if not row:
                return {
                    "tenant_id": tid,
                    "account_id": aid,
                    "canonical_peer_id": cid,
                    "highest_observed_id": 0,
                    "reconciled_boundary_id": 0,
                    "next_reconcile_cursor": 0,
                    "unread_count": 0,
                    "read_inbox_max_id": 0,
                    "read_outbox_max_id": 0,
                    "revision": 0,
                }
            return dict(row)

    async def update_watermarks(
        self,
        *,
        tenant_id: str,
        account_id: str,
        canonical_peer_id: str,
        observed_id: Optional[int] = None,
        reconciled_boundary_id: Optional[int] = None,
        next_reconcile_cursor: Optional[int] = None,
        unread_count: Optional[int] = None,
        unread_delta: int = 0,
        read_inbox_max_id: Optional[int] = None,
        read_outbox_max_id: Optional[int] = None,
        bump_revision: bool = False,
    ) -> Dict[str, Any]:
        """Atomically updates sync watermarks while keeping `reconciled_boundary_id` independent of `observed_id`."""
        await self.ensure_initialized()
        tid = str(tenant_id or "default")
        aid = str(account_id or "default")
        cid = str(canonical_peer_id)
        now = time.time()

        async with self._lock:
            async with self._connect() as db:
                row = await (
                    await db.execute(
                        "SELECT * FROM sync_peer_watermarks WHERE tenant_id = ? AND account_id = ? AND canonical_peer_id = ?",
                        (tid, aid, cid),
                    )
                ).fetchone()
                cur = dict(row) if row else {
                    "highest_observed_id": 0,
                    "reconciled_boundary_id": 0,
                    "next_reconcile_cursor": 0,
                    "unread_count": 0,
                    "read_inbox_max_id": 0,
                    "read_outbox_max_id": 0,
                    "revision": 0,
                }

                hi_obs = max(int(cur["highest_observed_id"]), int(observed_id or 0))
                rec_bound = (
                    max(int(cur["reconciled_boundary_id"]), int(reconciled_boundary_id))
                    if reconciled_boundary_id is not None
                    else int(cur["reconciled_boundary_id"])
                )
                next_cur = int(next_reconcile_cursor) if next_reconcile_cursor is not None else int(cur["next_reconcile_cursor"])

                if unread_count is not None:
                    new_unread = max(0, int(unread_count))
                else:
                    new_unread = max(0, int(cur["unread_count"]) + int(unread_delta))

                in_max = max(int(cur["read_inbox_max_id"]), int(read_inbox_max_id or 0))
                out_max = max(int(cur["read_outbox_max_id"]), int(read_outbox_max_id or 0))
                new_rev = int(cur["revision"]) + (1 if bump_revision else 0)

                await db.execute(
                    """
                    INSERT INTO sync_peer_watermarks (
                        tenant_id, account_id, canonical_peer_id,
                        highest_observed_id, reconciled_boundary_id, next_reconcile_cursor,
                        unread_count, read_inbox_max_id, read_outbox_max_id, revision, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(tenant_id, account_id, canonical_peer_id) DO UPDATE SET
                        highest_observed_id = excluded.highest_observed_id,
                        reconciled_boundary_id = excluded.reconciled_boundary_id,
                        next_reconcile_cursor = excluded.next_reconcile_cursor,
                        unread_count = excluded.unread_count,
                        read_inbox_max_id = excluded.read_inbox_max_id,
                        read_outbox_max_id = excluded.read_outbox_max_id,
                        revision = excluded.revision,
                        updated_at = excluded.updated_at
                    """,
                    (tid, aid, cid, hi_obs, rec_bound, next_cur, new_unread, in_max, out_max, new_rev, now),
                )
                await db.commit()
                self._write_ops_count += 1
                return {
                    "tenant_id": tid,
                    "account_id": aid,
                    "canonical_peer_id": cid,
                    "highest_observed_id": hi_obs,
                    "reconciled_boundary_id": rec_bound,
                    "next_reconcile_cursor": next_cur,
                    "unread_count": new_unread,
                    "read_inbox_max_id": in_max,
                    "read_outbox_max_id": out_max,
                    "revision": new_rev,
                    "updated_at": now,
                }

    async def record_incoming_message_tx(
        self,
        *,
        tenant_id: str,
        account_id: str,
        canonical_peer_id: str,
        msg_id: int,
        is_channel: bool,
        is_outgoing: bool,
        msg_event_id: str,
        msg_payload: Dict[str, Any],
        delta_event_id: str,
        delta_builder: Any,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Dict[str, Any]]:
        """Atomically indexes `msg_id`, updates peer watermarks, and journals message + dialog delta in one SQLite commit."""
        await self.ensure_initialized()
        tid = str(tenant_id or "default")
        aid = str(account_id or "default")
        cid = str(canonical_peer_id)
        now = time.time()

        async with self._lock:
            msg_dedup = f"{tid}:{aid}:{msg_event_id}"
            if msg_dedup in self._recent_event_ids:
                wm_cur = await self.get_watermarks(tid, aid, cid)
                return None, None, wm_cur

            async with self._connect() as db:
                await db.execute(
                    """
                    INSERT INTO sync_msg_peer_index (
                        tenant_id, account_id, msg_id, canonical_peer_id, is_channel, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(tenant_id, account_id, msg_id, canonical_peer_id) DO UPDATE SET
                        is_channel = excluded.is_channel,
                        updated_at = excluded.updated_at
                    """,
                    (tid, aid, int(msg_id), cid, 1 if is_channel else 0, now),
                )

                row = await (
                    await db.execute(
                        "SELECT * FROM sync_peer_watermarks WHERE tenant_id = ? AND account_id = ? AND canonical_peer_id = ?",
                        (tid, aid, cid),
                    )
                ).fetchone()
                cur = dict(row) if row else {
                    "highest_observed_id": 0,
                    "reconciled_boundary_id": 0,
                    "next_reconcile_cursor": 0,
                    "unread_count": 0,
                    "read_inbox_max_id": 0,
                    "read_outbox_max_id": 0,
                    "revision": 0,
                }

                is_truly_unseen_incoming = (
                    (not is_outgoing)
                    and (cid != aid)
                    and (int(msg_id) > int(cur["read_inbox_max_id"]))
                    and (int(msg_id) > int(cur["highest_observed_id"]))
                )
                unread_delta = 1 if is_truly_unseen_incoming else 0
                hi_obs = max(int(cur["highest_observed_id"]), int(msg_id))
                new_unread = max(0, int(cur["unread_count"]) + unread_delta)
                new_rev = int(cur["revision"]) + 1

                await db.execute(
                    """
                    INSERT INTO sync_peer_watermarks (
                        tenant_id, account_id, canonical_peer_id,
                        highest_observed_id, reconciled_boundary_id, next_reconcile_cursor,
                        unread_count, read_inbox_max_id, read_outbox_max_id, revision, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(tenant_id, account_id, canonical_peer_id) DO UPDATE SET
                        highest_observed_id = excluded.highest_observed_id,
                        unread_count = excluded.unread_count,
                        revision = excluded.revision,
                        updated_at = excluded.updated_at
                    """,
                    (
                        tid, aid, cid, hi_obs,
                        int(cur["reconciled_boundary_id"]), int(cur["next_reconcile_cursor"]),
                        new_unread, int(cur["read_inbox_max_id"]), int(cur["read_outbox_max_id"]),
                        new_rev, now,
                    ),
                )

                wm = {
                    "tenant_id": tid,
                    "account_id": aid,
                    "canonical_peer_id": cid,
                    "highest_observed_id": hi_obs,
                    "reconciled_boundary_id": int(cur["reconciled_boundary_id"]),
                    "next_reconcile_cursor": int(cur["next_reconcile_cursor"]),
                    "unread_count": new_unread,
                    "unread_delta": unread_delta,
                    "read_inbox_max_id": int(cur["read_inbox_max_id"]),
                    "read_outbox_max_id": int(cur["read_outbox_max_id"]),
                    "revision": new_rev,
                    "updated_at": now,
                }

                msg_enriched = {
                    **msg_payload,
                    "version": PROTOCOL_VERSION,
                    "event_id": msg_event_id,
                    "rev": new_rev,
                    "tenant_id": tid,
                    "account_id": aid,
                    "canonical_peer_id": cid,
                    "ts": round(now, 3),
                }
                cur_m = await db.execute(
                    """
                    INSERT OR IGNORE INTO sync_event_journal (
                        event_id, tenant_id, account_id, event_name, canonical_peer_id, revision, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (msg_event_id, tid, aid, "chat:message_new", cid, new_rev, json.dumps(msg_enriched), now),
                )
                added = 0
                if cur_m.rowcount == 0:
                    msg_enriched = None
                else:
                    msg_enriched["seq"] = int(cur_m.lastrowid)
                    added += 1

                delta_payload = delta_builder(unread_delta, new_unread)
                delta_enriched = {
                    **delta_payload,
                    "version": PROTOCOL_VERSION,
                    "event_id": delta_event_id,
                    "rev": new_rev,
                    "tenant_id": tid,
                    "account_id": aid,
                    "canonical_peer_id": cid,
                    "ts": round(now, 3),
                }
                cur_d = await db.execute(
                    """
                    INSERT OR IGNORE INTO sync_event_journal (
                        event_id, tenant_id, account_id, event_name, canonical_peer_id, revision, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (delta_event_id, tid, aid, "chats:dialog_delta", cid, new_rev, json.dumps(delta_enriched), now),
                )
                if cur_d.rowcount == 0:
                    delta_enriched = None
                else:
                    delta_enriched["seq"] = int(cur_d.lastrowid)
                    added += 1

                if added > 0:
                    await self._maybe_prune_scope_locked(db, tid, aid, now, added=added)
                await db.commit()
                self._write_ops_count += 1

                if len(self._recent_event_ids) > 10000:
                    self._recent_event_ids.clear()
                if msg_enriched is not None:
                    self._recent_event_ids.add(msg_dedup)
                if delta_enriched is not None:
                    self._recent_event_ids.add(f"{tid}:{aid}:{delta_event_id}")
                return msg_enriched, delta_enriched, wm

    async def clear_account_scope(self, tenant_id: str, account_id: Optional[str] = None) -> None:
        """Removes transient journal/index/watermark records when an account logs out or is replaced."""
        await self.ensure_initialized()
        tid = str(tenant_id or "default")
        async with self._lock:
            if account_id is not None:
                self._scope_event_counts.pop((tid, str(account_id)), None)
            else:
                for k in list(self._scope_event_counts.keys()):
                    if k[0] == tid:
                        self._scope_event_counts.pop(k, None)
            self._recent_event_ids.clear()
            async with self._connect() as db:
                if account_id is not None:
                    aid = str(account_id)
                    for tbl in ("sync_event_journal", "sync_journal_meta", "sync_msg_peer_index", "sync_peer_watermarks"):
                        await db.execute(f"DELETE FROM {tbl} WHERE tenant_id = ? AND account_id = ?", (tid, aid))
                else:
                    for tbl in ("sync_event_journal", "sync_journal_meta", "sync_msg_peer_index", "sync_peer_watermarks"):
                        await db.execute(f"DELETE FROM {tbl} WHERE tenant_id = ?", (tid,))
                await db.commit()


sync_journal = SyncJournal()
