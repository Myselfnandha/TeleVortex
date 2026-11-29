import asyncio
import json
import aiosqlite
import logging
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from app.auth import verify_auth, _get_verified_principal
import app.config as app_config
from app.models import UploadHistoryItem
from app.services.queue_manager import UploadItem

logger = logging.getLogger("history")

router = APIRouter(prefix="/api/history", tags=["history"], dependencies=[Depends(verify_auth)])

async def init_db():
    """Initializes SQLite database tables with WAL mode, indexes, and performance PRAGMAs."""
    db_path = str(app_config.DB_PATH)
    async with aiosqlite.connect(db_path, timeout=10.0) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA synchronous=NORMAL;")
        await db.execute("PRAGMA busy_timeout=10000;")
        await db.execute("PRAGMA temp_store=MEMORY;")
        await db.execute("PRAGMA cache_size=-64000;")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS upload_history (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default',
                filename TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                mime_type TEXT,
                chat_id TEXT NOT NULL,
                chat_name TEXT,
                message_id INTEGER,
                telegram_file_id TEXT,
                caption TEXT,
                send_as TEXT,
                status TEXT NOT NULL,
                error_message TEXT,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                parts_count INTEGER DEFAULT 1
            );
        """)
        # Migrate legacy upload_history lacking user_id column
        cur = await db.execute("PRAGMA table_info(upload_history)")
        hist_cols = {row[1] for row in await cur.fetchall()}
        if "user_id" not in hist_cols:
            await db.execute("ALTER TABLE upload_history ADD COLUMN user_id TEXT NOT NULL DEFAULT 'default'")

        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_history_created 
            ON upload_history (created_at DESC);
        """)
        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_history_user_created
            ON upload_history (user_id, created_at DESC);
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS cinema_videos_cache (
                user_id TEXT NOT NULL DEFAULT 'default',
                account_id TEXT NOT NULL DEFAULT 'default',
                chat_id TEXT NOT NULL,
                videos_json TEXT NOT NULL,
                video_count INTEGER NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (user_id, account_id, chat_id)
            );
        """)
        # Migrate legacy cinema_videos_cache tables lacking user_id or account_id column
        c_cur = await db.execute("PRAGMA table_info(cinema_videos_cache)")
        cinema_cols = {row[1] for row in await c_cur.fetchall()}
        if "user_id" not in cinema_cols or "account_id" not in cinema_cols:
            await db.execute("ALTER TABLE cinema_videos_cache RENAME TO cinema_videos_cache_legacy")
            await db.execute("""
                CREATE TABLE cinema_videos_cache (
                    user_id TEXT NOT NULL DEFAULT 'default',
                    account_id TEXT NOT NULL DEFAULT 'default',
                    chat_id TEXT NOT NULL,
                    videos_json TEXT NOT NULL,
                    video_count INTEGER NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, account_id, chat_id)
                );
            """)
            uid_expr = "user_id" if "user_id" in cinema_cols else "'default'"
            await db.execute(f"""
                INSERT INTO cinema_videos_cache (user_id, account_id, chat_id, videos_json, video_count, updated_at)
                SELECT {uid_expr}, 'default', chat_id, videos_json, video_count, updated_at FROM cinema_videos_cache_legacy
            """)
            await db.execute("DROP TABLE cinema_videos_cache_legacy")
        await db.commit()
    logger.info(f"Initialized high-performance upload history DB at {db_path}")


async def record_task_history(item: UploadItem):
    """Records or updates an upload task status in the SQLite history database."""
    try:
        created_str = datetime.fromtimestamp(item.created_at).strftime("%Y-%m-%d %H:%M:%S")
        completed_str = datetime.fromtimestamp(item.completed_at).strftime("%Y-%m-%d %H:%M:%S") if item.completed_at else None
        first_msg_id = item.message_ids[0] if item.message_ids else None
        uid = str(getattr(item, "user_id", None) or "default")

        async with aiosqlite.connect(str(app_config.DB_PATH), timeout=10.0) as db:
            await db.execute("""
                INSERT INTO upload_history (
                    id, user_id, filename, file_size, mime_type, chat_id, chat_name,
                    message_id, caption, send_as, status, error_message,
                    created_at, completed_at, parts_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status=excluded.status,
                    message_id=excluded.message_id,
                    error_message=excluded.error_message,
                    completed_at=excluded.completed_at,
                    parts_count=excluded.parts_count;
            """, (
                item.id,
                uid,
                item.display_filename,
                item.file_size,
                item.mime_type,
                str(item.chat_id),
                item.chat_name,
                first_msg_id,
                item.caption,
                item.send_as,
                item.status.value,
                item.error_message,
                created_str,
                completed_str,
                item.total_parts
            ))
            await db.commit()
    except Exception as e:
        logger.error(f"Failed to record history for task {item.id}: {e}")


@router.get("", response_model=List[UploadHistoryItem])
async def get_history(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """Fetch upload history ordered by newest first, scoped strictly by tenant."""
    limit = limit if isinstance(limit, int) else 50
    offset = offset if isinstance(offset, int) else 0
    principal = _get_verified_principal(request)
    try:
        async with aiosqlite.connect(str(app_config.DB_PATH), timeout=10.0) as db:
            await db.execute("PRAGMA busy_timeout=10000;")
            db.row_factory = aiosqlite.Row
            tbl_chk = await (await db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='upload_history'")).fetchone()
            if not tbl_chk:
                await init_db()
            if principal is not None and not principal.is_admin:
                cursor = await db.execute("""
                    SELECT * FROM upload_history
                    WHERE user_id = ?
                    ORDER BY created_at DESC
                    LIMIT ? OFFSET ?
                """, (str(principal.user_id), limit, offset))
            else:
                cursor = await db.execute("""
                    SELECT * FROM upload_history
                    ORDER BY created_at DESC
                    LIMIT ? OFFSET ?
                """, (limit, offset))
            rows = await cursor.fetchall()
            return [UploadHistoryItem(**dict(row)) for row in rows]
    except Exception as e:
        logger.error(f"Error fetching upload history: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to load upload history ({type(e).__name__}).")


@router.delete("/clear")
async def clear_history(request: Request):
    """Clears upload history records scoped strictly to the authenticated caller."""
    principal = _get_verified_principal(request)
    try:
        async with aiosqlite.connect(str(app_config.DB_PATH), timeout=10.0) as db:
            await db.execute("PRAGMA busy_timeout=10000;")
            if principal is not None and not principal.is_admin:
                cursor = await db.execute("DELETE FROM upload_history WHERE user_id = ?", (str(principal.user_id),))
            else:
                cursor = await db.execute("DELETE FROM upload_history")
            await db.commit()
            deleted_count = cursor.rowcount if cursor.rowcount is not None and cursor.rowcount >= 0 else 0
        return {"status": "success", "deleted": deleted_count, "message": "Upload history cleared"}
    except Exception as e:
        logger.error(f"Error clearing upload history: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to clear upload history.")


async def get_cinema_cached_videos_db(
    chat_id: str,
    user_id: Optional[str] = None,
    account_id: Optional[str] = None,
) -> Optional[dict]:
    """Retrieves cached video metadata list for a `(tenant, account, chat)` scope in <1ms."""
    uid = str(user_id) if user_id else "default"
    aid = str(account_id) if account_id else "default"
    try:
        async with aiosqlite.connect(str(app_config.DB_PATH), timeout=5.0) as db:
            await db.execute("PRAGMA busy_timeout=5000;")
            db.row_factory = aiosqlite.Row
            c_cur = await db.execute("PRAGMA table_info(cinema_videos_cache)")
            cols = {r[1] for r in await c_cur.fetchall()}
            if "account_id" in cols:
                cursor = await db.execute(
                    "SELECT videos_json, video_count, updated_at FROM cinema_videos_cache WHERE user_id = ? AND account_id = ? AND chat_id = ?",
                    (uid, aid, str(chat_id)),
                )
                row = await cursor.fetchone()
                # Safe compatibility fallback ONLY if caller omitted account_id or row lived in legacy default scope
                if row is None and aid != "default":
                    cursor = await db.execute(
                        "SELECT videos_json, video_count, updated_at FROM cinema_videos_cache WHERE user_id = ? AND account_id = 'default' AND chat_id = ?",
                        (uid, str(chat_id)),
                    )
                    row = await cursor.fetchone()
            else:
                cursor = await db.execute(
                    "SELECT videos_json, video_count, updated_at FROM cinema_videos_cache WHERE user_id = ? AND chat_id = ?",
                    (uid, str(chat_id)),
                )
                row = await cursor.fetchone()
            if row:
                parsed = await asyncio.to_thread(json.loads, row["videos_json"])
                return {
                    "chat_id": str(chat_id),
                    "account_id": aid,
                    "count": row["video_count"],
                    "videos": parsed,
                    "updated_at": row["updated_at"],
                }
    except Exception as e:
        logger.debug(f"SQLite cinema cache read notice: {e}")
    return None


async def save_cinema_cached_videos_db(
    chat_id: str,
    videos: list,
    user_id: Optional[str] = None,
    account_id: Optional[str] = None,
):
    """Persists fetched video metadata list for a `(tenant, account, chat)` scope into SQLite."""
    uid = str(user_id) if user_id else "default"
    aid = str(account_id) if account_id else "default"
    try:
        videos_json = json.dumps(videos)
        count = len(videos)
        now = datetime.now(timezone.utc).timestamp()
        async with aiosqlite.connect(str(app_config.DB_PATH), timeout=5.0) as db:
            c_cur = await db.execute("PRAGMA table_info(cinema_videos_cache)")
            cols = {r[1] for r in await c_cur.fetchall()}
            if "account_id" in cols:
                await db.execute(
                    """
                    INSERT INTO cinema_videos_cache (user_id, account_id, chat_id, videos_json, video_count, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, account_id, chat_id) DO UPDATE SET
                        videos_json = excluded.videos_json,
                        video_count = excluded.video_count,
                        updated_at = excluded.updated_at
                    """,
                    (uid, aid, str(chat_id), videos_json, count, now),
                )
            else:
                await db.execute(
                    """
                    INSERT INTO cinema_videos_cache (user_id, chat_id, videos_json, video_count, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, chat_id) DO UPDATE SET
                        videos_json = excluded.videos_json,
                        video_count = excluded.video_count,
                        updated_at = excluded.updated_at
                    """,
                    (uid, str(chat_id), videos_json, count, now),
                )
            await db.commit()
    except Exception as e:
        logger.debug(f"SQLite cinema cache write notice: {e}")
