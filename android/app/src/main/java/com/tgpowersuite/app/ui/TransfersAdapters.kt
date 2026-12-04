package com.tgpowersuite.app.ui

import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.tgpowersuite.app.R
import com.tgpowersuite.app.data.LocalDbHelper
import com.tgpowersuite.app.data.SnifferDetection
import com.tgpowersuite.app.data.TransferHistoryEntry
import com.tgpowersuite.app.data.WatchlistRule
import com.tgpowersuite.app.databinding.ItemActiveTransferBinding
import com.tgpowersuite.app.databinding.ItemEmptyNoticeBinding
import com.tgpowersuite.app.databinding.ItemSectionHeaderBinding
import com.tgpowersuite.app.databinding.ItemSnifferDetectionBinding
import com.tgpowersuite.app.databinding.ItemTransferHistoryBinding
import com.tgpowersuite.app.databinding.ItemWatchlistRuleBinding
import com.tgpowersuite.app.service.ActiveTransferItem
import java.util.Locale

sealed class TransfersFeedRow {
    data class SectionHeader(
        val key: String,
        val title: String,
        val actionLabel: String? = null,
    ) : TransfersFeedRow()

    data class ActiveRow(val item: ActiveTransferItem) : TransfersFeedRow()
    data class HistoryRow(val item: TransferHistoryEntry) : TransfersFeedRow()
    data class EmptyNotice(val key: String, val message: String) : TransfersFeedRow()
}

class TransfersFeedAdapter(
    private val onSectionAction: (String) -> Unit,
) : ListAdapter<TransfersFeedRow, RecyclerView.ViewHolder>(DIFF) {

    override fun getItemViewType(position: Int): Int = when (getItem(position)) {
        is TransfersFeedRow.SectionHeader -> TYPE_HEADER
        is TransfersFeedRow.ActiveRow -> TYPE_ACTIVE
        is TransfersFeedRow.HistoryRow -> TYPE_HISTORY
        is TransfersFeedRow.EmptyNotice -> TYPE_EMPTY
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): RecyclerView.ViewHolder {
        val inflater = LayoutInflater.from(parent.context)
        return when (viewType) {
            TYPE_HEADER -> HeaderVH(ItemSectionHeaderBinding.inflate(inflater, parent, false))
            TYPE_ACTIVE -> ActiveVH(ItemActiveTransferBinding.inflate(inflater, parent, false))
            TYPE_HISTORY -> HistoryVH(ItemTransferHistoryBinding.inflate(inflater, parent, false))
            else -> EmptyVH(ItemEmptyNoticeBinding.inflate(inflater, parent, false))
        }
    }

    override fun onBindViewHolder(holder: RecyclerView.ViewHolder, position: Int) {
        when (val row = getItem(position)) {
            is TransfersFeedRow.SectionHeader -> (holder as HeaderVH).bind(row)
            is TransfersFeedRow.ActiveRow -> (holder as ActiveVH).bind(row.item)
            is TransfersFeedRow.HistoryRow -> (holder as HistoryVH).bind(row.item)
            is TransfersFeedRow.EmptyNotice -> (holder as EmptyVH).bind(row.message)
        }
    }

    inner class HeaderVH(
        private val binding: ItemSectionHeaderBinding,
    ) : RecyclerView.ViewHolder(binding.root) {
        fun bind(row: TransfersFeedRow.SectionHeader) {
            binding.tvSectionTitle.text = row.title
            if (row.actionLabel != null) {
                binding.btnSectionAction.visibility = View.VISIBLE
                binding.btnSectionAction.text = row.actionLabel
                binding.btnSectionAction.setOnClickListener { onSectionAction(row.key) }
            } else {
                binding.btnSectionAction.visibility = View.GONE
            }
        }
    }

    inner class ActiveVH(
        private val binding: ItemActiveTransferBinding,
    ) : RecyclerView.ViewHolder(binding.root) {
        fun bind(item: ActiveTransferItem) {
            val ctx = binding.root.context
            val isUpload = item.kind == LocalDbHelper.KIND_UPLOAD
            binding.tvActiveKind.text = if (isUpload) "UPLOAD" else "DOWNLOAD"
            val accentColor = ThemeManager.color(
                ctx,
                if (isUpload) R.attr.suiteAccentTertiary else R.attr.suiteAccentPrimary,
            )
            binding.tvActiveKind.setTextColor(accentColor)
            binding.root.strokeColor = accentColor
            binding.progressActiveTransfer.setIndicatorColor(
                ThemeManager.color(ctx, R.attr.suiteAccentPrimary),
            )
            binding.tvActiveFilename.text = item.filename

            if (item.totalBytes > 0L) {
                binding.progressActiveTransfer.isIndeterminate = false
                binding.progressActiveTransfer.progress = item.progressPercent
                binding.tvActiveStats.text =
                    "${item.progressPercent}% • ${UiFormatters.formatSpeed(item.speedBps)} • " +
                    "${UiFormatters.formatBytes(item.progressBytes)} / ${UiFormatters.formatBytes(item.totalBytes)}"
            } else {
                binding.progressActiveTransfer.isIndeterminate = true
                binding.tvActiveStats.text =
                    "${UiFormatters.formatBytes(item.progressBytes)} • ${UiFormatters.formatSpeed(item.speedBps)}"
            }
        }
    }

    inner class HistoryVH(
        private val binding: ItemTransferHistoryBinding,
    ) : RecyclerView.ViewHolder(binding.root) {
        fun bind(item: TransferHistoryEntry) {
            val ctx = binding.root.context
            val isUpload = item.kind == LocalDbHelper.KIND_UPLOAD
            binding.ivHistoryKind.setImageResource(
                if (isUpload) R.drawable.ic_upload_cinema else R.drawable.ic_download_cinema,
            )
            binding.ivHistoryKind.imageTintList = ThemeManager.colorStateList(
                ctx,
                if (isUpload) R.attr.suiteAccentTertiary else R.attr.suiteAccentSecondary,
            )
            binding.tvHistoryFilename.text = item.filename

            val sizeText = if (item.sizeBytes > 0L) UiFormatters.formatBytes(item.sizeBytes) else "--"
            val timeText = UiFormatters.formatEpochMillis(item.createdAt)
            binding.tvHistoryMeta.text = "$sizeText • $timeText"

            binding.tvHistoryStatus.text = item.status.uppercase(Locale.US)
            val (badgeBg, statusAttr) = when (item.status) {
                LocalDbHelper.STATUS_COMPLETED -> R.drawable.bg_pill_badge to R.attr.suiteSuccess
                LocalDbHelper.STATUS_FAILED, LocalDbHelper.STATUS_CANCELLED ->
                    R.drawable.bg_pill_badge_outlined to R.attr.suiteError
                else -> R.drawable.bg_pill_badge_outlined to R.attr.suiteAccentSecondary
            }
            binding.tvHistoryStatus.setBackgroundResource(badgeBg)
            binding.tvHistoryStatus.setTextColor(ThemeManager.color(ctx, statusAttr))
        }
    }

    inner class EmptyVH(
        private val binding: ItemEmptyNoticeBinding,
    ) : RecyclerView.ViewHolder(binding.root) {
        fun bind(msg: String) {
            binding.tvEmptyNotice.text = msg
        }
    }

    private companion object {
        const val TYPE_HEADER = 1
        const val TYPE_ACTIVE = 2
        const val TYPE_HISTORY = 3
        const val TYPE_EMPTY = 4

        val DIFF = object : DiffUtil.ItemCallback<TransfersFeedRow>() {
            override fun areItemsTheSame(a: TransfersFeedRow, b: TransfersFeedRow): Boolean {
                return when {
                    a is TransfersFeedRow.SectionHeader && b is TransfersFeedRow.SectionHeader -> a.key == b.key
                    a is TransfersFeedRow.ActiveRow && b is TransfersFeedRow.ActiveRow -> a.item.id == b.item.id
                    a is TransfersFeedRow.HistoryRow && b is TransfersFeedRow.HistoryRow -> a.item.id == b.item.id
                    a is TransfersFeedRow.EmptyNotice && b is TransfersFeedRow.EmptyNotice -> a.key == b.key
                    else -> false
                }
            }

            override fun areContentsTheSame(a: TransfersFeedRow, b: TransfersFeedRow): Boolean = a == b
        }
    }
}

sealed class SnifferFeedRow {
    data class SectionHeader(val key: String, val title: String) : SnifferFeedRow()
    data class RuleRow(val rule: WatchlistRule) : SnifferFeedRow()
    data class DetectionRow(val detection: SnifferDetection) : SnifferFeedRow()
    data class EmptyNotice(val key: String, val message: String) : SnifferFeedRow()
}

class SnifferFeedAdapter(
    private val onToggleRule: (WatchlistRule, Boolean) -> Unit,
    private val onDeleteRule: (WatchlistRule) -> Unit,
    private val onStreamDetection: (SnifferDetection) -> Unit,
    private val onDownloadDetection: (SnifferDetection) -> Unit,
    private val onToggleWatched: (SnifferDetection) -> Unit,
) : ListAdapter<SnifferFeedRow, RecyclerView.ViewHolder>(DIFF) {

    override fun getItemViewType(position: Int): Int = when (getItem(position)) {
        is SnifferFeedRow.SectionHeader -> TYPE_HEADER
        is SnifferFeedRow.RuleRow -> TYPE_RULE
        is SnifferFeedRow.DetectionRow -> TYPE_DETECTION
        is SnifferFeedRow.EmptyNotice -> TYPE_EMPTY
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): RecyclerView.ViewHolder {
        val inflater = LayoutInflater.from(parent.context)
        return when (viewType) {
            TYPE_HEADER -> HeaderVH(ItemSectionHeaderBinding.inflate(inflater, parent, false))
            TYPE_RULE -> RuleVH(ItemWatchlistRuleBinding.inflate(inflater, parent, false))
            TYPE_DETECTION -> DetectionVH(ItemSnifferDetectionBinding.inflate(inflater, parent, false))
            else -> EmptyVH(ItemEmptyNoticeBinding.inflate(inflater, parent, false))
        }
    }

    override fun onBindViewHolder(holder: RecyclerView.ViewHolder, position: Int) {
        when (val row = getItem(position)) {
            is SnifferFeedRow.SectionHeader -> (holder as HeaderVH).bind(row.title)
            is SnifferFeedRow.RuleRow -> (holder as RuleVH).bind(row.rule)
            is SnifferFeedRow.DetectionRow -> (holder as DetectionVH).bind(row.detection)
            is SnifferFeedRow.EmptyNotice -> (holder as EmptyVH).bind(row.message)
        }
    }

    inner class HeaderVH(
        private val binding: ItemSectionHeaderBinding,
    ) : RecyclerView.ViewHolder(binding.root) {
        fun bind(title: String) {
            binding.tvSectionTitle.text = title
            binding.btnSectionAction.visibility = View.GONE
        }
    }

    inner class RuleVH(
        private val binding: ItemWatchlistRuleBinding,
    ) : RecyclerView.ViewHolder(binding.root) {
        fun bind(rule: WatchlistRule) {
            binding.tvRuleChatTitle.text = rule.chatTitle
            binding.tvRulePattern.text = "Pattern: ${rule.pattern}"
            binding.tvRuleLastSeen.text = if (rule.lastSeenMsgId > 0L) {
                "Last seen message #${rule.lastSeenMsgId}"
            } else {
                "Waiting for first scan"
            }
            binding.switchRuleEnabled.setOnCheckedChangeListener(null)
            binding.switchRuleEnabled.isChecked = rule.enabled
            binding.switchRuleEnabled.setOnCheckedChangeListener { _, isChecked ->
                onToggleRule(rule, isChecked)
            }
            binding.btnDeleteRule.setOnClickListener { onDeleteRule(rule) }
        }
    }

    inner class DetectionVH(
        private val binding: ItemSnifferDetectionBinding,
    ) : RecyclerView.ViewHolder(binding.root) {
        fun bind(det: SnifferDetection) {
            val ctx = binding.root.context
            binding.tvDetectionTitle.text = det.title.ifBlank { det.filename }

            val sizeText = if (det.sizeBytes > 0L) UiFormatters.formatBytes(det.sizeBytes) else "Media"
            val seenText = UiFormatters.formatEpochMillis(det.seenAt)
            binding.tvDetectionMeta.text = "$sizeText • Msg #${det.messageId} • $seenText"

            if (det.watched) {
                binding.tvDetectionBadge.text = "WATCHED"
                binding.tvDetectionBadge.setBackgroundResource(R.drawable.bg_pill_badge_outlined)
                binding.tvDetectionBadge.setTextColor(ThemeManager.color(ctx, R.attr.suiteTextMuted))
                binding.btnDetectionWatched.text = "Unwatched"
            } else {
                binding.tvDetectionBadge.text = "NEW"
                binding.tvDetectionBadge.setBackgroundResource(R.drawable.bg_pill_badge)
                binding.tvDetectionBadge.setTextColor(ThemeManager.color(ctx, R.attr.suiteAccentPrimary))
                binding.btnDetectionWatched.text = "Mark Watched"
            }

            binding.btnDetectionStream.setOnClickListener { onStreamDetection(det) }
            binding.btnDetectionDownload.setOnClickListener { onDownloadDetection(det) }
            binding.btnDetectionWatched.setOnClickListener { onToggleWatched(det) }
        }
    }

    inner class EmptyVH(
        private val binding: ItemEmptyNoticeBinding,
    ) : RecyclerView.ViewHolder(binding.root) {
        fun bind(msg: String) {
            binding.tvEmptyNotice.text = msg
        }
    }

    private companion object {
        const val TYPE_HEADER = 1
        const val TYPE_RULE = 2
        const val TYPE_DETECTION = 3
        const val TYPE_EMPTY = 4

        val DIFF = object : DiffUtil.ItemCallback<SnifferFeedRow>() {
            override fun areItemsTheSame(a: SnifferFeedRow, b: SnifferFeedRow): Boolean {
                return when {
                    a is SnifferFeedRow.SectionHeader && b is SnifferFeedRow.SectionHeader -> a.key == b.key
                    a is SnifferFeedRow.RuleRow && b is SnifferFeedRow.RuleRow -> a.rule.id == b.rule.id
                    a is SnifferFeedRow.DetectionRow && b is SnifferFeedRow.DetectionRow ->
                        a.detection.id == b.detection.id
                    a is SnifferFeedRow.EmptyNotice && b is SnifferFeedRow.EmptyNotice -> a.key == b.key
                    else -> false
                }
            }

            override fun areContentsTheSame(a: SnifferFeedRow, b: SnifferFeedRow): Boolean = a == b
        }
    }
}
