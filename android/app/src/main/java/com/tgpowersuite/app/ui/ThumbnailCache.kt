package com.tgpowersuite.app.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache
import android.widget.ImageView
import com.tgpowersuite.app.TgPowerApp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream

/**
 * Lightweight two-tier Bitmap cache: memory LruCache + disk cache under
 * `cacheDir/tg_core/thumbnails/`. Survives process death so thumbnails are not
 * all re-fetched from the Rust core on every return.
 */
object ThumbnailCache {

    private const val MAX_DIM_PX = 480
    private const val DISK_CACHE_DIR = "tg_core/thumbnails"

    private val memory: LruCache<String, Bitmap> by lazy {
        val maxKb = (Runtime.getRuntime().maxMemory() / 1024L / 10L)
            .toInt()
            .coerceIn(4 * 1024, 24 * 1024)
        object : LruCache<String, Bitmap>(maxKb) {
            override fun sizeOf(key: String, value: Bitmap): Int {
                return (value.byteCount / 1024).coerceAtLeast(1)
            }
        }
    }

    private fun diskCacheDir(context: Context): File {
        return File(context.cacheDir, DISK_CACHE_DIR).apply { mkdirs() }
    }

    fun clear() {
        memory.evictAll()
        // Disk files are cleaned up lazily via pruneStale on next context-aware call.
    }

    /**
     * Loads a thumbnail for [chatId]_[messageId] into [imageView].
     * Resolution order: memory cache -> disk cache -> fetch from Rust core.
     */
    fun loadInto(
        imageView: ImageView,
        scope: CoroutineScope,
        context: Context,
        chatId: Long,
        messageId: Long,
        hasThumb: Boolean,
        placeholderRes: Int,
    ) {
        val key = "${chatId}_${messageId}"
        imageView.tag = key

        val cached = memory.get(key)
        if (cached != null && !cached.isRecycled) {
            imageView.setImageBitmap(cached)
            imageView.scaleType = ImageView.ScaleType.CENTER_CROP
            return
        }

        // Check disk cache synchronously is not possible here; do it async.
        imageView.setImageResource(placeholderRes)
        imageView.scaleType = ImageView.ScaleType.CENTER_INSIDE

        if (!hasThumb || chatId == 0L || messageId == 0L) return

        scope.launch {
            val bitmap = withContext(Dispatchers.IO) {
                memory.get(key)?.let { return@withContext it }

                // Try disk cache.
                val diskFile = File(diskCacheDir(context), "$key.jpg")
                if (diskFile.exists()) {
                    runCatching { BitmapFactory.decodeFile(diskFile.absolutePath) }
                        .getOrNull()?.let { bmp ->
                            memory.put(key, bmp)
                            return@withContext bmp
                        }
                }

                val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrNull()
                    ?: return@withContext null
                val bytes = runCatching { api.fetchThumbnailBytes(chatId, messageId) }.getOrNull()
                    ?: return@withContext null
                decodeSampledBitmap(bytes, MAX_DIM_PX, MAX_DIM_PX)?.also { bmp ->
                    memory.put(key, bmp)
                    // Persist to disk cache.
                    runCatching {
                        val out = FileOutputStream(diskFile)
                        out.use { bmp.compress(Bitmap.CompressFormat.JPEG, 85, out) }
                    }
                }
            }
            if (bitmap != null && imageView.tag == key) {
                imageView.setImageBitmap(bitmap)
                imageView.scaleType = ImageView.ScaleType.CENTER_CROP
            }
        }
    }

    private fun decodeSampledBitmap(bytes: ByteArray, reqWidth: Int, reqHeight: Int): Bitmap? {
        if (bytes.isEmpty()) return null
        return runCatching {
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
            val opts = BitmapFactory.Options().apply {
                inSampleSize = calculateInSampleSize(bounds, reqWidth, reqHeight)
                inPreferredConfig = Bitmap.Config.RGB_565
            }
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
        }.getOrNull()
    }

    private fun calculateInSampleSize(
        options: BitmapFactory.Options,
        reqWidth: Int,
        reqHeight: Int,
    ): Int {
        val height = options.outHeight
        val width = options.outWidth
        var inSampleSize = 1
        if (height > reqHeight || width > reqWidth) {
            val halfHeight = height / 2
            val halfWidth = width / 2
            while (halfHeight / inSampleSize >= reqHeight && halfWidth / inSampleSize >= reqWidth) {
                inSampleSize *= 2
            }
        }
        return inSampleSize.coerceAtLeast(1)
    }

    /** Removes stale disk thumbnail files older than 24h. Call from a context-aware scope. */
    fun pruneStaleDiskCache(context: Context) {
        val dir = diskCacheDir(context)
        if (!dir.exists() || !dir.isDirectory) return
        val cutoff = System.currentTimeMillis() - 24L * 60L * 60L * 1000L
        dir.listFiles()?.forEach { f ->
            if (f.isFile && f.lastModified() < cutoff) {
                runCatching { f.delete() }
            }
        }
    }
}
