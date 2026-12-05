package com.tgpowersuite.app.data

import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper

data class ContinueWatchingEntry(
    val chatId: Long,
    val messageId: Long,
    val title: String,
    val filename: String,
    val positionMs: Long,
    val durationMs: Long,
    val updatedAt: Long,
) {
    val progressPercent: Int
        get() = if (durationMs > 0L) ((positionMs * 100L) / durationMs).toInt().coerceIn(0, 100) else 0
}

data class TransferHistoryEntry(
    val id: Long,
    val kind: String,
    val chatId: Long,
    val messageId: Long,
    val filename: String,
    val sizeBytes: Long,
    val status: String,
    val uriOrPath: String,
    val createdAt: Long,
)

data class WatchlistRule(
    val id: Long,
    val chatId: Long,
    val chatTitle: String,
    val pattern: String,
    val enabled: Boolean,
    val lastSeenMsgId: Long,
    val createdAt: Long,
)

data class SnifferDetection(
    val id: Long,
    val ruleId: Long,
    val chatId: Long,
    val messageId: Long,
    val title: String,
    val filename: String,
    val sizeBytes: Long,
    val seenAt: Long,
    val watched: Boolean,
)

/**
 * Lightweight SQLiteOpenHelper storage (zero Room/kapt overhead) for playback resume state,
 * upload/download transfer history, watchlist rules, and sniffer detections.
 */
class LocalDbHelper(context: Context) :
    SQLiteOpenHelper(context.applicationContext, DATABASE_NAME, null, DATABASE_VERSION) {

    override fun onConfigure(db: SQLiteDatabase) {
        super.onConfigure(db)
        db.setForeignKeyConstraintsEnabled(true)
        db.enableWriteAheadLogging()
    }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE $TABLE_CONTINUE_WATCHING (
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                filename TEXT NOT NULL,
                position_ms INTEGER NOT NULL DEFAULT 0,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, message_id)
            )
            """.trimIndent()
        )
        db.execSQL(
            "CREATE INDEX idx_continue_updated ON $TABLE_CONTINUE_WATCHING(updated_at DESC)"
        )

        db.execSQL(
            """
            CREATE TABLE $TABLE_TRANSFER_HISTORY (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL DEFAULT 0,
                filename TEXT NOT NULL,
                size_bytes INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                uri_or_path TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL
            )
            """.trimIndent()
        )
        db.execSQL(
            "CREATE INDEX idx_transfer_created ON $TABLE_TRANSFER_HISTORY(created_at DESC)"
        )

        db.execSQL(
            """
            CREATE TABLE $TABLE_WATCHLIST_RULES (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                chat_title TEXT NOT NULL,
                pattern TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_seen_msg_id INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            )
            """.trimIndent()
        )

        db.execSQL(
            """
            CREATE TABLE $TABLE_SNIFFER_DETECTIONS (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                filename TEXT NOT NULL,
                size_bytes INTEGER NOT NULL DEFAULT 0,
                seen_at INTEGER NOT NULL,
                watched INTEGER NOT NULL DEFAULT 0,
                UNIQUE(rule_id, chat_id, message_id)
            )
            """.trimIndent()
        )
        db.execSQL(
            "CREATE INDEX idx_detections_seen ON $TABLE_SNIFFER_DETECTIONS(seen_at DESC)"
        )
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        if (oldVersion < newVersion) {
            // Migration path for future schema changes.
            // Example pattern for bumping DATABASE_VERSION:
            // if (oldVersion < 2) { db.execSQL("ALTER TABLE ...") }
            //
            // Never drop tables here without a data-preserving migration, as
            // existing user data (continue-watching, transfers, watchlist, detections)
            // would be silently destroyed.
            android.util.Log.w(
                "LocalDbHelper",
                "Upgrading DB from v$oldVersion to v$newVersion — no migration defined.",
            )
        }
    }

    // --- Continue Watching ---

    fun upsertContinueWatching(
        chatId: Long,
        messageId: Long,
        title: String,
        filename: String,
        positionMs: Long,
        durationMs: Long,
        updatedAt: Long = System.currentTimeMillis(),
    ) {
        val values = ContentValues().apply {
            put("chat_id", chatId)
            put("message_id", messageId)
            put("title", title)
            put("filename", filename)
            put("position_ms", positionMs.coerceAtLeast(0L))
            put("duration_ms", durationMs.coerceAtLeast(0L))
            put("updated_at", updatedAt)
        }
        writableDatabase.insertWithOnConflict(
            TABLE_CONTINUE_WATCHING,
            null,
            values,
            SQLiteDatabase.CONFLICT_REPLACE,
        )
    }

    fun getContinueWatchingEntry(chatId: Long, messageId: Long): ContinueWatchingEntry? {
        return readableDatabase.query(
            TABLE_CONTINUE_WATCHING,
            null,
            "chat_id = ? AND message_id = ?",
            arrayOf(chatId.toString(), messageId.toString()),
            null,
            null,
            null,
        ).use { cursor ->
            if (cursor.moveToFirst()) cursor.toContinueWatching() else null
        }
    }

    fun getContinueWatching(limit: Int = 30): List<ContinueWatchingEntry> {
        return readableDatabase.query(
            TABLE_CONTINUE_WATCHING,
            null,
            null,
            null,
            null,
            null,
            "updated_at DESC",
            limit.toString(),
        ).mapRows { it.toContinueWatching() }
    }

    fun deleteContinueWatching(chatId: Long, messageId: Long) {
        writableDatabase.delete(
            TABLE_CONTINUE_WATCHING,
            "chat_id = ? AND message_id = ?",
            arrayOf(chatId.toString(), messageId.toString()),
        )
    }

    // --- Transfer History ---

    fun insertTransfer(
        kind: String,
        chatId: Long,
        messageId: Long,
        filename: String,
        sizeBytes: Long,
        status: String,
        uriOrPath: String = "",
        createdAt: Long = System.currentTimeMillis(),
    ): Long {
        val values = ContentValues().apply {
            put("kind", kind)
            put("chat_id", chatId)
            put("message_id", messageId)
            put("filename", filename)
            put("size_bytes", sizeBytes)
            put("status", status)
            put("uri_or_path", uriOrPath)
            put("created_at", createdAt)
        }
        return writableDatabase.insert(TABLE_TRANSFER_HISTORY, null, values)
    }

    fun updateTransferStatus(
        id: Long,
        status: String,
        sizeBytes: Long? = null,
        uriOrPath: String? = null,
    ) {
        if (id <= 0L) return
        val values = ContentValues().apply {
            put("status", status)
            if (sizeBytes != null) put("size_bytes", sizeBytes)
            if (uriOrPath != null) put("uri_or_path", uriOrPath)
        }
        writableDatabase.update(
            TABLE_TRANSFER_HISTORY,
            values,
            "id = ?",
            arrayOf(id.toString()),
        )
    }

    fun getTransferHistory(limit: Int = 100): List<TransferHistoryEntry> {
        return readableDatabase.query(
            TABLE_TRANSFER_HISTORY,
            null,
            null,
            null,
            null,
            null,
            "created_at DESC, id DESC",
            limit.toString(),
        ).mapRows { it.toTransferHistory() }
    }

    fun clearTransferHistory() {
        writableDatabase.delete(TABLE_TRANSFER_HISTORY, null, null)
    }

    // --- Watchlist Rules ---

    fun insertWatchlistRule(
        chatId: Long,
        chatTitle: String,
        pattern: String,
        enabled: Boolean = true,
        lastSeenMsgId: Long = 0L,
        createdAt: Long = System.currentTimeMillis(),
    ): Long {
        val values = ContentValues().apply {
            put("chat_id", chatId)
            put("chat_title", chatTitle)
            put("pattern", pattern.trim())
            put("enabled", if (enabled) 1 else 0)
            put("last_seen_msg_id", lastSeenMsgId)
            put("created_at", createdAt)
        }
        return writableDatabase.insert(TABLE_WATCHLIST_RULES, null, values)
    }

    fun setWatchlistRuleEnabled(ruleId: Long, enabled: Boolean) {
        val values = ContentValues().apply { put("enabled", if (enabled) 1 else 0) }
        writableDatabase.update(
            TABLE_WATCHLIST_RULES,
            values,
            "id = ?",
            arrayOf(ruleId.toString()),
        )
    }

    fun updateWatchlistLastSeen(ruleId: Long, lastSeenMsgId: Long) {
        val values = ContentValues().apply { put("last_seen_msg_id", lastSeenMsgId) }
        writableDatabase.update(
            TABLE_WATCHLIST_RULES,
            values,
            "id = ?",
            arrayOf(ruleId.toString()),
        )
    }

    fun getWatchlistRules(enabledOnly: Boolean = false): List<WatchlistRule> {
        val selection = if (enabledOnly) "enabled = 1" else null
        return readableDatabase.query(
            TABLE_WATCHLIST_RULES,
            null,
            selection,
            null,
            null,
            null,
            "created_at DESC, id DESC",
        ).mapRows { it.toWatchlistRule() }
    }

    fun deleteWatchlistRule(ruleId: Long) {
        writableDatabase.delete(TABLE_WATCHLIST_RULES, "id = ?", arrayOf(ruleId.toString()))
    }

    // --- Sniffer Detections ---

    fun insertDetectionIfNew(
        ruleId: Long,
        chatId: Long,
        messageId: Long,
        title: String,
        filename: String,
        sizeBytes: Long,
        seenAt: Long = System.currentTimeMillis(),
    ): Long {
        val values = ContentValues().apply {
            put("rule_id", ruleId)
            put("chat_id", chatId)
            put("message_id", messageId)
            put("title", title)
            put("filename", filename)
            put("size_bytes", sizeBytes)
            put("seen_at", seenAt)
            put("watched", 0)
        }
        return writableDatabase.insertWithOnConflict(
            TABLE_SNIFFER_DETECTIONS,
            null,
            values,
            SQLiteDatabase.CONFLICT_IGNORE,
        )
    }

    fun getSnifferDetections(limit: Int = 100, unwatchedOnly: Boolean = false): List<SnifferDetection> {
        val selection = if (unwatchedOnly) "watched = 0" else null
        return readableDatabase.query(
            TABLE_SNIFFER_DETECTIONS,
            null,
            selection,
            null,
            null,
            null,
            "seen_at DESC, id DESC",
            limit.toString(),
        ).mapRows { it.toSnifferDetection() }
    }

    fun markDetectionWatched(detectionId: Long, watched: Boolean = true) {
        val values = ContentValues().apply { put("watched", if (watched) 1 else 0) }
        writableDatabase.update(
            TABLE_SNIFFER_DETECTIONS,
            values,
            "id = ?",
            arrayOf(detectionId.toString()),
        )
    }

    fun markMessageWatched(chatId: Long, messageId: Long) {
        val values = ContentValues().apply { put("watched", 1) }
        writableDatabase.update(
            TABLE_SNIFFER_DETECTIONS,
            values,
            "chat_id = ? AND message_id = ?",
            arrayOf(chatId.toString(), messageId.toString()),
        )
    }

    fun countUnwatchedDetections(): Int {
        return readableDatabase.rawQuery(
            "SELECT COUNT(*) FROM $TABLE_SNIFFER_DETECTIONS WHERE watched = 0",
            null,
        ).use { cursor ->
            if (cursor.moveToFirst()) cursor.getInt(0) else 0
        }
    }

    private inline fun <T> Cursor.mapRows(mapper: (Cursor) -> T): List<T> = use { c ->
        val out = ArrayList<T>(c.count.coerceAtLeast(0))
        while (c.moveToNext()) {
            out.add(mapper(c))
        }
        out
    }

    private fun Cursor.toContinueWatching() = ContinueWatchingEntry(
        chatId = getLong(getColumnIndexOrThrow("chat_id")),
        messageId = getLong(getColumnIndexOrThrow("message_id")),
        title = getString(getColumnIndexOrThrow("title")),
        filename = getString(getColumnIndexOrThrow("filename")),
        positionMs = getLong(getColumnIndexOrThrow("position_ms")),
        durationMs = getLong(getColumnIndexOrThrow("duration_ms")),
        updatedAt = getLong(getColumnIndexOrThrow("updated_at")),
    )

    private fun Cursor.toTransferHistory() = TransferHistoryEntry(
        id = getLong(getColumnIndexOrThrow("id")),
        kind = getString(getColumnIndexOrThrow("kind")),
        chatId = getLong(getColumnIndexOrThrow("chat_id")),
        messageId = getLong(getColumnIndexOrThrow("message_id")),
        filename = getString(getColumnIndexOrThrow("filename")),
        sizeBytes = getLong(getColumnIndexOrThrow("size_bytes")),
        status = getString(getColumnIndexOrThrow("status")),
        uriOrPath = getString(getColumnIndexOrThrow("uri_or_path")),
        createdAt = getLong(getColumnIndexOrThrow("created_at")),
    )

    private fun Cursor.toWatchlistRule() = WatchlistRule(
        id = getLong(getColumnIndexOrThrow("id")),
        chatId = getLong(getColumnIndexOrThrow("chat_id")),
        chatTitle = getString(getColumnIndexOrThrow("chat_title")),
        pattern = getString(getColumnIndexOrThrow("pattern")),
        enabled = getInt(getColumnIndexOrThrow("enabled")) == 1,
        lastSeenMsgId = getLong(getColumnIndexOrThrow("last_seen_msg_id")),
        createdAt = getLong(getColumnIndexOrThrow("created_at")),
    )

    private fun Cursor.toSnifferDetection() = SnifferDetection(
        id = getLong(getColumnIndexOrThrow("id")),
        ruleId = getLong(getColumnIndexOrThrow("rule_id")),
        chatId = getLong(getColumnIndexOrThrow("chat_id")),
        messageId = getLong(getColumnIndexOrThrow("message_id")),
        title = getString(getColumnIndexOrThrow("title")),
        filename = getString(getColumnIndexOrThrow("filename")),
        sizeBytes = getLong(getColumnIndexOrThrow("size_bytes")),
        seenAt = getLong(getColumnIndexOrThrow("seen_at")),
        watched = getInt(getColumnIndexOrThrow("watched")) == 1,
    )

    companion object {
        const val DATABASE_NAME = "tg_power_suite.db"
        const val DATABASE_VERSION = 1

        const val TABLE_CONTINUE_WATCHING = "continue_watching"
        const val TABLE_TRANSFER_HISTORY = "transfer_history"
        const val TABLE_WATCHLIST_RULES = "watchlist_rules"
        const val TABLE_SNIFFER_DETECTIONS = "sniffer_detections"

        const val KIND_UPLOAD = "upload"
        const val KIND_DOWNLOAD = "download"

        const val STATUS_PENDING = "pending"
        const val STATUS_RUNNING = "running"
        const val STATUS_COMPLETED = "completed"
        const val STATUS_FAILED = "failed"
        const val STATUS_CANCELLED = "cancelled"
    }
}
