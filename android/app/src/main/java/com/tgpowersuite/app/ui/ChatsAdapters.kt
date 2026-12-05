package com.tgpowersuite.app.ui

import android.graphics.drawable.GradientDrawable
import android.text.method.LinkMovementMethod
import android.text.util.Linkify
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.google.android.material.button.MaterialButton
import com.tgpowersuite.app.R
import com.tgpowersuite.app.core.CoreDialog
import com.tgpowersuite.app.core.CoreMedia
import com.tgpowersuite.app.core.CoreMessage
import com.tgpowersuite.app.databinding.ItemChatMessageBinding
import com.tgpowersuite.app.databinding.ItemDialogBinding
import kotlinx.coroutines.CoroutineScope

class DialogAdapter(
    private val onClick: (CoreDialog) -> Unit,
) : ListAdapter<CoreDialog, DialogAdapter.ViewHolder>(DIFF) {

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): ViewHolder {
        val binding = ItemDialogBinding.inflate(LayoutInflater.from(parent.context), parent, false)
        return ViewHolder(binding)
    }

    override fun onBindViewHolder(holder: ViewHolder, position: Int) {
        holder.bind(getItem(position))
    }

    inner class ViewHolder(
        private val binding: ItemDialogBinding,
    ) : RecyclerView.ViewHolder(binding.root) {

        fun bind(dialog: CoreDialog) {
            val ctx = binding.root.context
            binding.tvDialogTitle.text = dialog.title
            binding.tvDialogInitials.text = if (dialog.kind == MainSessionViewModel.KIND_SAVED_MESSAGES) {
                "SM"
            } else {
                UiFormatters.initialsFor(dialog.title)
            }

            val density = ctx.resources.displayMetrics.density
            val strokePx = (1.25f * density).toInt().coerceAtLeast(1)
            val (bgColor, strokeColor, textColor, kindLabel) = when (dialog.kind) {
                MainSessionViewModel.KIND_SAVED_MESSAGES -> {
                    val accent = ThemeManager.color(ctx, R.attr.suiteAccentPrimary)
                    QuadColors(
                        ThemeManager.color(ctx, R.attr.suiteAccentPrimaryContainer),
                        accent,
                        accent,
                        "Saved Messages",
                    )
                }
                "channel" -> {
                    val accent = ThemeManager.color(ctx, R.attr.suiteAccentSecondary)
                    QuadColors(
                        ThemeManager.color(ctx, R.attr.suiteAccentSecondaryContainer),
                        accent,
                        accent,
                        "Channel",
                    )
                }
                "group" -> {
                    val accent = ThemeManager.color(ctx, R.attr.suiteAccentTertiary)
                    QuadColors(
                        ThemeManager.withAlpha(accent, 0.18f),
                        accent,
                        accent,
                        "Group",
                    )
                }
                else -> QuadColors(
                    ThemeManager.color(ctx, R.attr.suiteSurfaceVariant),
                    ThemeManager.color(ctx, R.attr.suiteOutline),
                    ThemeManager.color(ctx, R.attr.suiteTextPrimary),
                    "Direct Chat",
                )
            }

            (binding.tvDialogInitials.background?.mutate() as? GradientDrawable)?.let { circle ->
                circle.setColor(bgColor)
                circle.setStroke(strokePx, strokeColor)
                binding.tvDialogInitials.background = circle
            }
            binding.tvDialogInitials.setTextColor(textColor)

            val subtitle = buildString {
                append(kindLabel)
                if (!dialog.username.isNullOrBlank()) {
                    append(" • @").append(dialog.username)
                }
            }
            binding.tvDialogSubtitle.text = subtitle

            if (dialog.unreadCount > 0) {
                binding.tvDialogUnread.visibility = View.VISIBLE
                binding.tvDialogUnread.text = dialog.unreadCount.toString()
            } else {
                binding.tvDialogUnread.visibility = View.GONE
            }

            binding.root.setOnClickListener { onClick(dialog) }
        }
    }

    private data class QuadColors(
        val bgColor: Int,
        val strokeColor: Int,
        val textColor: Int,
        val kindLabel: String,
    )

    private companion object {
        val DIFF = object : DiffUtil.ItemCallback<CoreDialog>() {
            override fun areItemsTheSame(oldItem: CoreDialog, newItem: CoreDialog): Boolean =
                oldItem.chatId == newItem.chatId && oldItem.kind == newItem.kind

            override fun areContentsTheSame(oldItem: CoreDialog, newItem: CoreDialog): Boolean =
                oldItem == newItem
        }
    }
}

class ChatMessageAdapter(
    private val scope: CoroutineScope,
    private val onStreamMedia: (CoreMessage, CoreMedia) -> Unit,
    private val onDownloadMedia: (CoreMessage, CoreMedia) -> Unit,
    private val onOpenUrl: (String) -> Unit,
) : ListAdapter<CoreMessage, ChatMessageAdapter.ViewHolder>(DIFF) {

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): ViewHolder {
        val binding = ItemChatMessageBinding.inflate(LayoutInflater.from(parent.context), parent, false)
        return ViewHolder(binding)
    }

    override fun onBindViewHolder(holder: ViewHolder, position: Int) {
        holder.bind(getItem(position))
    }

    inner class ViewHolder(
        private val binding: ItemChatMessageBinding,
    ) : RecyclerView.ViewHolder(binding.root) {

        fun bind(msg: CoreMessage) {
            val ctx = binding.root.context
            binding.tvMsgSender.text = msg.senderName.ifBlank { "Telegram" }
            binding.tvMsgDate.text = UiFormatters.formatEpochSeconds(msg.date)

            if (msg.text.isNotBlank()) {
                binding.tvMsgText.visibility = View.VISIBLE
                binding.tvMsgText.text = msg.text
                Linkify.addLinks(binding.tvMsgText, Linkify.WEB_URLS)
                binding.tvMsgText.movementMethod = LinkMovementMethod.getInstance()
            } else {
                binding.tvMsgText.visibility = View.GONE
                binding.tvMsgText.text = ""
            }

            // Show links from msg.links that are not already verbatim in msg.text (e.g., TextUrl/WebPage)
            val extraLinks = msg.links.filter { link ->
                link.isNotBlank() && !msg.text.contains(link, ignoreCase = true)
            }
            binding.msgExtraLinksContainer.removeAllViews()
            if (extraLinks.isNotEmpty()) {
                binding.msgExtraLinksContainer.visibility = View.VISIBLE
                for (url in extraLinks.take(4)) {
                    val btn = MaterialButton(
                        ctx,
                        null,
                        com.google.android.material.R.attr.materialButtonOutlinedStyle,
                    ).apply {
                        text = url
                        textSize = 11f
                        maxLines = 1
                        isAllCaps = false
                        setTextColor(ThemeManager.color(ctx, R.attr.suiteAccentSecondary))
                        strokeColor = ThemeManager.colorStateList(ctx, R.attr.suiteOutline)
                        setOnClickListener { onOpenUrl(url) }
                    }
                    binding.msgExtraLinksContainer.addView(btn)
                }
            } else {
                binding.msgExtraLinksContainer.visibility = View.GONE
            }

            val media = msg.media
            if (media == null) {
                binding.msgMediaCard.visibility = View.GONE
            } else {
                binding.msgMediaCard.visibility = View.VISIBLE
                binding.tvMsgMediaFilename.text = media.filename

                val metaParts = mutableListOf(media.kind.uppercase())
                if (media.sizeBytes > 0L) metaParts += UiFormatters.formatBytes(media.sizeBytes)
                if (media.durationSecs > 0) metaParts += UiFormatters.formatDurationSecs(media.durationSecs)
                if (media.width > 0 && media.height > 0) metaParts += "${media.width}×${media.height}"
                binding.tvMsgMediaMeta.text = metaParts.joinToString(" • ")

                val placeholder = when {
                    media.kind == "video" || media.mimeType.startsWith("video/") -> R.drawable.ic_play_cinema
                    else -> R.drawable.ic_download_cinema
                }
                ThumbnailCache.loadInto(
                    imageView = binding.ivMsgMediaThumb,
                    scope = scope,
                    context = binding.root.context,
                    chatId = msg.chatId,
                    messageId = msg.messageId,
                    hasThumb = media.hasThumb,
                    placeholderRes = placeholder,
                )

                val streamable = media.kind in setOf("video", "audio", "voice") ||
                    media.mimeType.startsWith("video/") ||
                    media.mimeType.startsWith("audio/")
                binding.btnMsgStream.visibility = if (streamable) View.VISIBLE else View.GONE
                binding.btnMsgStream.setOnClickListener { onStreamMedia(msg, media) }
                binding.btnMsgDownload.setOnClickListener { onDownloadMedia(msg, media) }
            }
        }
    }

    private companion object {
        val DIFF = object : DiffUtil.ItemCallback<CoreMessage>() {
            override fun areItemsTheSame(oldItem: CoreMessage, newItem: CoreMessage): Boolean =
                oldItem.chatId == newItem.chatId && oldItem.messageId == newItem.messageId

            override fun areContentsTheSame(oldItem: CoreMessage, newItem: CoreMessage): Boolean =
                oldItem == newItem
        }
    }
}
