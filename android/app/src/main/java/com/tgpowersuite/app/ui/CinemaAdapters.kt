package com.tgpowersuite.app.ui

import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.tgpowersuite.app.R
import com.tgpowersuite.app.core.CoreMessage
import com.tgpowersuite.app.data.ContinueWatchingEntry
import com.tgpowersuite.app.databinding.ItemCinemaVideoBinding
import com.tgpowersuite.app.databinding.ItemContinueWatchingBinding
import com.tgpowersuite.app.databinding.ItemContinueWatchingSectionBinding
import com.tgpowersuite.app.databinding.ItemLoadMoreBinding
import kotlinx.coroutines.CoroutineScope

class ContinueWatchingAdapter(
    private val scope: CoroutineScope,
    private val onResume: (ContinueWatchingEntry) -> Unit,
    private val onDismiss: (ContinueWatchingEntry) -> Unit,
) : ListAdapter<ContinueWatchingEntry, ContinueWatchingAdapter.ViewHolder>(DIFF) {

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): ViewHolder {
        val binding = ItemContinueWatchingBinding.inflate(
            LayoutInflater.from(parent.context),
            parent,
            false,
        )
        return ViewHolder(binding)
    }

    override fun onBindViewHolder(holder: ViewHolder, position: Int) {
        holder.bind(getItem(position))
    }

    inner class ViewHolder(
        private val binding: ItemContinueWatchingBinding,
    ) : RecyclerView.ViewHolder(binding.root) {

        fun bind(entry: ContinueWatchingEntry) {
            binding.tvContinueTitle.text = entry.title.ifBlank { entry.filename }
            val posText = UiFormatters.formatDurationMs(entry.positionMs)
            val durText = if (entry.durationMs > 0L) {
                " / ${UiFormatters.formatDurationMs(entry.durationMs)}"
            } else {
                ""
            }
            val pct = entry.progressPercent
            binding.tvContinueTime.text = if (entry.durationMs > 0L) {
                "$posText$durText • $pct%"
            } else {
                "Resume at $posText"
            }
            binding.progressContinue.progress = if (entry.durationMs > 0L) pct else 0

            ThumbnailCache.loadInto(
                imageView = binding.ivContinueThumb,
                scope = scope,
                context = binding.root.context,
                chatId = entry.chatId,
                messageId = entry.messageId,
                hasThumb = true,
                placeholderRes = R.drawable.ic_play_cinema,
            )

            binding.root.setOnClickListener { onResume(entry) }
            binding.root.setOnLongClickListener {
                onDismiss(entry)
                true
            }
            binding.btnContinueDismiss.setOnClickListener { onDismiss(entry) }
        }
    }

    private companion object {
        val DIFF = object : DiffUtil.ItemCallback<ContinueWatchingEntry>() {
            override fun areItemsTheSame(a: ContinueWatchingEntry, b: ContinueWatchingEntry): Boolean =
                a.chatId == b.chatId && a.messageId == b.messageId

            override fun areContentsTheSame(a: ContinueWatchingEntry, b: ContinueWatchingEntry): Boolean =
                a == b
        }
    }
}

sealed class CinemaFeedRow {
    data class ContinueWatchingStrip(val items: List<ContinueWatchingEntry>) : CinemaFeedRow()
    data class VideoRow(val message: CoreMessage) : CinemaFeedRow()
    data class LoadMoreFooter(val loading: Boolean) : CinemaFeedRow()
}

class CinemaFeedAdapter(
    private val scope: CoroutineScope,
    private val onResumeContinue: (ContinueWatchingEntry) -> Unit,
    private val onDismissContinue: (ContinueWatchingEntry) -> Unit,
    private val onStreamVideo: (CoreMessage) -> Unit,
    private val onDownloadVideo: (CoreMessage) -> Unit,
    private val onLoadMore: () -> Unit,
) : ListAdapter<CinemaFeedRow, RecyclerView.ViewHolder>(DIFF) {

    private val sharedViewPool = RecyclerView.RecycledViewPool()

    override fun getItemViewType(position: Int): Int = when (getItem(position)) {
        is CinemaFeedRow.ContinueWatchingStrip -> TYPE_CONTINUE_STRIP
        is CinemaFeedRow.VideoRow -> TYPE_VIDEO
        is CinemaFeedRow.LoadMoreFooter -> TYPE_LOAD_MORE
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): RecyclerView.ViewHolder {
        val inflater = LayoutInflater.from(parent.context)
        return when (viewType) {
            TYPE_CONTINUE_STRIP -> {
                val binding = ItemContinueWatchingSectionBinding.inflate(inflater, parent, false)
                ContinueSectionVH(binding)
            }
            TYPE_VIDEO -> {
                val binding = ItemCinemaVideoBinding.inflate(inflater, parent, false)
                VideoVH(binding)
            }
            else -> {
                val binding = ItemLoadMoreBinding.inflate(inflater, parent, false)
                LoadMoreVH(binding)
            }
        }
    }

    override fun onBindViewHolder(holder: RecyclerView.ViewHolder, position: Int) {
        when (val row = getItem(position)) {
            is CinemaFeedRow.ContinueWatchingStrip -> (holder as ContinueSectionVH).bind(row)
            is CinemaFeedRow.VideoRow -> (holder as VideoVH).bind(row.message)
            is CinemaFeedRow.LoadMoreFooter -> (holder as LoadMoreVH).bind(row)
        }
    }

    inner class ContinueSectionVH(
        private val binding: ItemContinueWatchingSectionBinding,
    ) : RecyclerView.ViewHolder(binding.root) {

        private val horizontalAdapter = ContinueWatchingAdapter(
            scope = scope,
            onResume = onResumeContinue,
            onDismiss = onDismissContinue,
        )

        init {
            binding.rvContinueWatching.apply {
                layoutManager = LinearLayoutManager(context, LinearLayoutManager.HORIZONTAL, false)
                adapter = horizontalAdapter
                setRecycledViewPool(sharedViewPool)
            }
        }

        fun bind(row: CinemaFeedRow.ContinueWatchingStrip) {
            binding.tvContinueCount.text = row.items.size.toString()
            horizontalAdapter.submitList(row.items)
        }
    }

    inner class VideoVH(
        private val binding: ItemCinemaVideoBinding,
    ) : RecyclerView.ViewHolder(binding.root) {

        fun bind(msg: CoreMessage) {
            val media = msg.media
            val filename = media?.filename?.takeIf { it.isNotBlank() }
                ?: msg.text.lineSequence().firstOrNull()?.take(60)
                ?: "Media #${msg.messageId}"

            binding.tvCinemaTitle.text = filename

            val caption = msg.text.trim()
            if (caption.isNotEmpty() && caption != filename) {
                binding.tvCinemaCaption.visibility = View.VISIBLE
                binding.tvCinemaCaption.text = caption
            } else if (msg.senderName.isNotBlank()) {
                binding.tvCinemaCaption.visibility = View.VISIBLE
                binding.tvCinemaCaption.text = msg.senderName
            } else {
                binding.tvCinemaCaption.visibility = View.GONE
            }

            val durationText = media?.durationSecs?.let { UiFormatters.formatDurationSecs(it) }.orEmpty()
            if (durationText.isNotEmpty()) {
                binding.tvCinemaDurationBadge.visibility = View.VISIBLE
                binding.tvCinemaDurationBadge.text = durationText
            } else {
                binding.tvCinemaDurationBadge.visibility = View.GONE
            }

            val metaParts = mutableListOf<String>()
            if (media != null && media.sizeBytes > 0L) {
                metaParts += UiFormatters.formatBytes(media.sizeBytes)
            }
            if (media != null && media.width > 0 && media.height > 0) {
                metaParts += "${media.width}×${media.height}"
            }
            if (media != null && media.kind.isNotBlank()) {
                metaParts += media.kind.uppercase()
            }
            binding.tvCinemaMeta.text = metaParts.joinToString(" • ")

            ThumbnailCache.loadInto(
                imageView = binding.ivCinemaThumb,
                scope = scope,
                context = binding.root.context,
                chatId = msg.chatId,
                messageId = msg.messageId,
                hasThumb = media?.hasThumb == true,
                placeholderRes = R.drawable.ic_play_cinema,
            )

            val streamable = media != null && (
                media.kind in setOf("video", "audio", "voice") ||
                    media.mimeType.startsWith("video/") ||
                    media.mimeType.startsWith("audio/")
                )
            binding.btnCinemaStream.visibility = if (streamable) View.VISIBLE else View.GONE
            binding.btnCinemaStream.setOnClickListener { onStreamVideo(msg) }
            binding.btnCinemaDownload.setOnClickListener { onDownloadVideo(msg) }
        }
    }

    inner class LoadMoreVH(
        private val binding: ItemLoadMoreBinding,
    ) : RecyclerView.ViewHolder(binding.root) {
        fun bind(row: CinemaFeedRow.LoadMoreFooter) {
            binding.btnLoadMoreFooter.isEnabled = !row.loading
            binding.btnLoadMoreFooter.text = if (row.loading) "Loading older..." else "Load Older Media"
            binding.btnLoadMoreFooter.setOnClickListener { onLoadMore() }
        }
    }

    private companion object {
        const val TYPE_CONTINUE_STRIP = 1
        const val TYPE_VIDEO = 2
        const val TYPE_LOAD_MORE = 3

        val DIFF = object : DiffUtil.ItemCallback<CinemaFeedRow>() {
            override fun areItemsTheSame(oldItem: CinemaFeedRow, newItem: CinemaFeedRow): Boolean {
                return when {
                    oldItem is CinemaFeedRow.ContinueWatchingStrip &&
                        newItem is CinemaFeedRow.ContinueWatchingStrip -> true
                    oldItem is CinemaFeedRow.VideoRow && newItem is CinemaFeedRow.VideoRow ->
                        oldItem.message.chatId == newItem.message.chatId &&
                            oldItem.message.messageId == newItem.message.messageId
                    oldItem is CinemaFeedRow.LoadMoreFooter &&
                        newItem is CinemaFeedRow.LoadMoreFooter -> true
                    else -> false
                }
            }

            override fun areContentsTheSame(oldItem: CinemaFeedRow, newItem: CinemaFeedRow): Boolean =
                oldItem == newItem
        }
    }
}
