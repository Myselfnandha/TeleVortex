package com.tgpowersuite.app.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache
import android.widget.ImageView
import com.tgpowersuite.app.TgPowerApp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Lightweight in-memory LRU Bitmap cache backed by `CoreApiClient.fetchThumbnailBytes`.
 */
object ThumbnailCache {

    private const val MAX_DIM_PX = 480

    private val cache: LruCache<String, Bitmap> by lazy {
        val maxKb = (Runtime.getRuntime().maxMemory() / 1024L / 10L)
            .toInt()
            .coerceIn(4 * 1024, 24 * 1024)
        object : LruCache<String, Bitmap>(maxKb) {
            override fun sizeOf(key: String, value: Bitmap): Int {
                return (value.byteCount / 1024).coerceAtLeast(1)
            }
        }
    }

    fun clear() {
        cache.evictAll()
    }

    fun loadInto(
        imageView: ImageView,
        scope: CoroutineScope,
        chatId: Long,
        messageId: Long,
        hasThumb: Boolean,
        placeholderRes: Int,
    ) {
        val key = "${chatId}_${messageId}"
        imageView.tag = key

        val cached = cache.get(key)
        if (cached != null && !cached.isRecycled) {
            imageView.setImageBitmap(cached)
            imageView.scaleType = ImageView.ScaleType.CENTER_CROP
            return
        }

        imageView.setImageResource(placeholderRes)
        imageView.scaleType = ImageView.ScaleType.CENTER_INSIDE

        if (!hasThumb || chatId == 0L || messageId == 0L) return

        scope.launch {
            val bitmap = withContext(Dispatchers.IO) {
                val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrNull()
                    ?: return@withContext null
                val bytes = runCatching { api.fetchThumbnailBytes(chatId, messageId) }.getOrNull()
                    ?: return@withContext null
                decodeSampledBitmap(bytes, MAX_DIM_PX, MAX_DIM_PX)?.also { bmp ->
                    cache.put(key, bmp)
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
}
