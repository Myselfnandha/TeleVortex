package com.tgpowersuite.app.ui

import android.net.Uri
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.activity.result.contract.ActivityResultContracts
import androidx.fragment.app.Fragment
import androidx.fragment.app.activityViewModels
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.work.WorkInfo
import androidx.work.WorkManager
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.snackbar.Snackbar
import com.tgpowersuite.app.R
import com.tgpowersuite.app.TgPowerApp
import com.tgpowersuite.app.core.CoreDialog
import com.tgpowersuite.app.data.SnifferDetection
import com.tgpowersuite.app.data.WatchlistRule
import com.tgpowersuite.app.databinding.DialogAddWatchlistRuleBinding
import com.tgpowersuite.app.databinding.FragmentTransfersBinding
import com.tgpowersuite.app.service.ExternalPlayerLauncher
import com.tgpowersuite.app.service.PlaybackContext
import com.tgpowersuite.app.service.SnifferWatchlistWorker
import com.tgpowersuite.app.service.StreamingForegroundService
import kotlinx.coroutines.launch

class TransfersFragment : Fragment() {

    private var _binding: FragmentTransfersBinding? = null
    private val binding get() = _binding!!

    private val sessionVm: MainSessionViewModel by activityViewModels()

    private lateinit var transfersAdapter: TransfersFeedAdapter
    private lateinit var snifferAdapter: SnifferFeedAdapter

    private var selectedUploadChat: CoreDialog? = null
    private var previousActiveCount = 0

    private val pickSingleDocLauncher = registerForActivityResult(
        ActivityResultContracts.OpenDocument(),
    ) { uri ->
        if (uri != null) {
            handlePickedUris(listOf(uri))
        }
    }

    private val pickMultipleDocsLauncher = registerForActivityResult(
        ActivityResultContracts.OpenMultipleDocuments(),
    ) { uris ->
        if (uris.isNotEmpty()) {
            handlePickedUris(uris)
        }
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?,
    ): View {
        _binding = FragmentTransfersBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)

        transfersAdapter = TransfersFeedAdapter { actionKey ->
            if (actionKey == KEY_HISTORY) {
                MaterialAlertDialogBuilder(requireContext(), R.style.ThemeOverlay_TGPowerSuite_AlertDialog)
                    .setTitle("Clear Transfer History?")
                    .setMessage("Removes completed and failed records from local history.")
                    .setNegativeButton("Cancel", null)
                    .setPositiveButton("Clear") { _, _ ->
                        TgPowerApp.instance.localDb.clearTransferHistory()
                        refreshTransfersFeed()
                    }
                    .show()
            } else if (actionKey == KEY_ACTIVE_STREAM) {
                StreamingForegroundService.stopStreamingSession(requireContext())
            }
        }

        snifferAdapter = SnifferFeedAdapter(
            onToggleRule = { rule, enabled ->
                TgPowerApp.instance.localDb.setWatchlistRuleEnabled(rule.id, enabled)
                refreshSnifferFeed()
            },
            onDeleteRule = { rule ->
                MaterialAlertDialogBuilder(requireContext(), R.style.ThemeOverlay_TGPowerSuite_AlertDialog)
                    .setTitle("Delete Watchlist Rule?")
                    .setMessage("Stop watching ${rule.chatTitle} for '${rule.pattern}'?")
                    .setNegativeButton("Cancel", null)
                    .setPositiveButton("Delete") { _, _ ->
                        TgPowerApp.instance.localDb.deleteWatchlistRule(rule.id)
                        refreshSnifferFeed()
                    }
                    .show()
            },
            onStreamDetection = ::streamDetection,
            onDownloadDetection = ::downloadDetection,
            onToggleWatched = { det ->
                TgPowerApp.instance.localDb.markDetectionWatched(det.id, !det.watched)
                refreshSnifferFeed()
            },
        )

        binding.rvTransfers.layoutManager = LinearLayoutManager(requireContext())
        binding.rvTransfers.adapter = transfersAdapter

        binding.rvSniffer.layoutManager = LinearLayoutManager(requireContext())
        binding.rvSniffer.adapter = snifferAdapter

        binding.toggleTransfersSegment.addOnButtonCheckedListener { _, checkedId, isChecked ->
            if (!isChecked) return@addOnButtonCheckedListener
            val showSniffer = checkedId == R.id.btnSegSniffer
            binding.paneTransfers.visibility = if (showSniffer) View.GONE else View.VISIBLE
            binding.paneSniffer.visibility = if (showSniffer) View.VISIBLE else View.GONE
            if (showSniffer) {
                refreshSnifferFeed()
            } else {
                refreshTransfersFeed()
            }
        }

        binding.btnUploadPickChat.setOnClickListener {
            val dialogs = sessionVm.dialogs.value
            if (dialogs.isEmpty()) {
                sessionVm.refreshDialogs(force = true)
                Snackbar.make(binding.root, "Loading chats...", Snackbar.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            AuthDialogs.showChatPickerDialog(
                context = requireContext(),
                dialogs = dialogs,
                title = "Upload Destination",
            ) { chosen ->
                selectedUploadChat = chosen
                binding.btnUploadPickChat.text = "Target: ${chosen.title} ▾"
            }
        }

        binding.btnPickSingleFile.setOnClickListener {
            pickSingleDocLauncher.launch(arrayOf("*/*"))
        }

        binding.btnPickMultipleFiles.setOnClickListener {
            pickMultipleDocsLauncher.launch(arrayOf("*/*"))
        }

        val ctx = requireContext()
        val accentColors = intArrayOf(
            ThemeManager.color(ctx, R.attr.suiteAccentPrimary),
            ThemeManager.color(ctx, R.attr.suiteAccentSecondary),
        )
        val swipeBg = ThemeManager.color(ctx, R.attr.suiteSurfaceVariant)
        binding.swipeTransfers.setColorSchemeColors(*accentColors)
        binding.swipeTransfers.setProgressBackgroundColorSchemeColor(swipeBg)
        binding.swipeTransfers.setOnRefreshListener {
            refreshTransfersFeed()
            binding.swipeTransfers.isRefreshing = false
        }

        binding.btnSnifferAddRule.setOnClickListener { showAddRuleDialog() }
        binding.btnSnifferScanNow.setOnClickListener { triggerSnifferScanNow() }
        binding.chipSnifferUnwatchedOnly.setOnCheckedChangeListener { _, _ -> refreshSnifferFeed() }

        binding.swipeSniffer.setColorSchemeColors(*accentColors)
        binding.swipeSniffer.setProgressBackgroundColorSchemeColor(swipeBg)
        binding.swipeSniffer.setOnRefreshListener {
            refreshSnifferFeed()
            binding.swipeSniffer.isRefreshing = false
        }

        observeState()
        refreshTransfersFeed()
        refreshSnifferFeed()
    }

    override fun onResume() {
        super.onResume()
        refreshTransfersFeed()
        refreshSnifferFeed()
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }

    private fun observeState() {
        viewLifecycleOwner.lifecycleScope.launch {
            viewLifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch {
                    sessionVm.dialogs.collect { dialogs ->
                        if (dialogs.isNotEmpty() && selectedUploadChat == null) {
                            val saved = dialogs.firstOrNull {
                                it.kind == MainSessionViewModel.KIND_SAVED_MESSAGES
                            } ?: dialogs.first()
                            selectedUploadChat = saved
                            binding.btnUploadPickChat.text = "Target: ${saved.title} ▾"
                        }
                    }
                }

                launch {
                    StreamingForegroundService.state.collect { svcState ->
                        val count = svcState.activeTransfers.size
                        if (count < previousActiveCount) {
                            // A transfer finished/failed -> refresh persisted history
                            UiFormatters.pruneOldUploadStagingFiles(
                                requireContext(),
                                svcState.activeTransfers,
                            )
                        }
                        previousActiveCount = count
                        refreshTransfersFeed(svcState)
                    }
                }

                launch {
                    sessionVm.playbackSaved.collect {
                        refreshSnifferFeed()
                    }
                }

                launch {
                    WorkManager.getInstance(requireContext())
                        .getWorkInfosForUniqueWorkFlow("tg_sniffer_watchlist_once")
                        .collect { infos ->
                            val latest = infos.firstOrNull()
                            val b = _binding ?: return@collect
                            when (latest?.state) {
                                WorkInfo.State.RUNNING, WorkInfo.State.ENQUEUED -> {
                                    b.tvSnifferScanStatus.visibility = View.VISIBLE
                                    b.tvSnifferScanStatus.text = "Scanning enabled watchlist channels..."
                                    b.btnSnifferScanNow.isEnabled = false
                                }
                                WorkInfo.State.SUCCEEDED -> {
                                    b.tvSnifferScanStatus.visibility = View.GONE
                                    b.btnSnifferScanNow.isEnabled = true
                                    refreshSnifferFeed()
                                }
                                WorkInfo.State.FAILED, WorkInfo.State.CANCELLED -> {
                                    b.tvSnifferScanStatus.visibility = View.GONE
                                    b.btnSnifferScanNow.isEnabled = true
                                }
                                else -> {
                                    b.tvSnifferScanStatus.visibility = View.GONE
                                    b.btnSnifferScanNow.isEnabled = true
                                }
                            }
                        }
                }
            }
        }
    }

    private fun handlePickedUris(uris: List<Uri>) {
        val target = selectedUploadChat ?: sessionVm.dialogs.value.firstOrNull()
        if (target == null) {
            Snackbar.make(binding.root, "Wait for chats to load or select a target chat first.", Snackbar.LENGTH_LONG).show()
            return
        }
        val caption = binding.etUploadCaption.text?.toString()?.trim().orEmpty()
        val appContext = requireContext().applicationContext

        binding.tvUploadStagingStatus.visibility = View.VISIBLE
        binding.tvUploadStagingStatus.text = "Staging ${uris.size} file(s)..."
        binding.btnPickSingleFile.isEnabled = false
        binding.btnPickMultipleFiles.isEnabled = false

        viewLifecycleOwner.lifecycleScope.launch {
            var stagedCount = 0
            var firstError: String? = null
            uris.forEachIndexed { idx, uri ->
                val stagedRes = UiFormatters.stageContentUriToUploads(appContext, uri, idx)
                stagedRes.onSuccess { staged ->
                    StreamingForegroundService.enqueueUpload(
                        context = appContext,
                        chatId = target.chatId,
                        sourceUriOrPath = staged.file.absolutePath,
                        filename = staged.filename,
                        mimeType = staged.mimeType,
                        caption = if (idx == 0) caption else "",
                    )
                    stagedCount++
                }.onFailure { err ->
                    if (firstError == null) firstError = err.message
                }
            }

            val b = _binding ?: return@launch
            b.tvUploadStagingStatus.visibility = View.GONE
            b.btnPickSingleFile.isEnabled = true
            b.btnPickMultipleFiles.isEnabled = true

            if (stagedCount > 0) {
                b.etUploadCaption.setText("")
                Snackbar.make(
                    b.root,
                    "Queued $stagedCount upload(s) to ${target.title}",
                    Snackbar.LENGTH_LONG,
                ).show()
            } else {
                Snackbar.make(
                    b.root,
                    firstError ?: "Failed to read selected file(s)",
                    Snackbar.LENGTH_LONG,
                ).show()
            }
        }
    }

    private fun showAddRuleDialog() {
        val dialogs = sessionVm.dialogs.value
        if (dialogs.isEmpty()) {
            sessionVm.refreshDialogs(force = true)
            Snackbar.make(binding.root, "Loading chats first...", Snackbar.LENGTH_SHORT).show()
            return
        }

        val dialogBinding = DialogAddWatchlistRuleBinding.inflate(layoutInflater)
        var pickedChat: CoreDialog? = dialogs.firstOrNull { it.kind == "channel" } ?: dialogs.firstOrNull()
        pickedChat?.let { dialogBinding.btnRulePickChat.text = "${it.title} ▾" }

        dialogBinding.btnRulePickChat.setOnClickListener {
            AuthDialogs.showChatPickerDialog(
                context = requireContext(),
                dialogs = dialogs,
                title = "Watch Channel or Chat",
            ) { chosen ->
                pickedChat = chosen
                dialogBinding.btnRulePickChat.text = "${chosen.title} ▾"
            }
        }

        val dlg = MaterialAlertDialogBuilder(requireContext(), R.style.ThemeOverlay_TGPowerSuite_AlertDialog)
            .setTitle("Add Watchlist Rule")
            .setView(dialogBinding.root)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Add Rule", null)
            .create()

        dlg.setOnShowListener {
            dlg.getButton(android.app.AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val chat = pickedChat
                val pattern = dialogBinding.etRulePattern.text?.toString()?.trim().orEmpty()
                if (chat == null) {
                    dialogBinding.tvRuleError.visibility = View.VISIBLE
                    dialogBinding.tvRuleError.text = "Select a channel or chat."
                    return@setOnClickListener
                }
                if (pattern.isEmpty()) {
                    dialogBinding.tvRuleError.visibility = View.VISIBLE
                    dialogBinding.tvRuleError.text = "Enter a match pattern (e.g. 1080p, * or regex:...)."
                    return@setOnClickListener
                }
                TgPowerApp.instance.localDb.insertWatchlistRule(
                    chatId = chat.chatId,
                    chatTitle = chat.title,
                    pattern = pattern,
                    enabled = true,
                )
                dlg.dismiss()
                refreshSnifferFeed()
                Snackbar.make(binding.root, "Watchlist rule added for ${chat.title}", Snackbar.LENGTH_SHORT).show()
            }
        }
        dlg.show()
    }

    private fun triggerSnifferScanNow() {
        val rules = TgPowerApp.instance.localDb.getWatchlistRules(enabledOnly = true)
        if (rules.isEmpty()) {
            Snackbar.make(binding.root, "Add and enable at least one watchlist rule first.", Snackbar.LENGTH_SHORT).show()
            return
        }
        SnifferWatchlistWorker.runNow(requireContext())
        Snackbar.make(binding.root, "Sniffer scan started...", Snackbar.LENGTH_SHORT).show()
    }

    private fun streamDetection(det: SnifferDetection) {
        val host = activity as? MainPlaybackHost ?: return
        val db = TgPowerApp.instance.localDb
        val existingPos = db.getContinueWatchingEntry(det.chatId, det.messageId)?.positionMs ?: 0L
        val filename = det.filename.ifBlank { det.title }
        host.launchPlayback(
            playback = PlaybackContext(
                chatId = det.chatId,
                messageId = det.messageId,
                title = det.title.ifBlank { filename },
                filename = filename,
            ),
            mimeType = ExternalPlayerLauncher.resolveMimeType(filename, null),
            resumePositionMs = existingPos,
        )
        db.markDetectionWatched(det.id, true)
        refreshSnifferFeed()
    }

    private fun downloadDetection(det: SnifferDetection) {
        val host = activity as? MainPlaybackHost ?: return
        val filename = det.filename.ifBlank { "${det.title}.bin" }
        host.enqueueDownload(
            chatId = det.chatId,
            messageId = det.messageId,
            filename = filename,
            mimeType = ExternalPlayerLauncher.resolveMimeType(filename, null),
            sizeBytes = det.sizeBytes,
        )
    }

    private fun refreshTransfersFeed(
        svcState: com.tgpowersuite.app.service.StreamingServiceState = StreamingForegroundService.state.value,
    ) {
        if (_binding == null) return
        val rows = mutableListOf<TransfersFeedRow>()
        val activeTitle = if (svcState.isStreamingPlayback && !svcState.streamTitle.isNullOrBlank()) {
            "Active Transfers (Streaming: ${svcState.streamTitle})"
        } else {
            "Active Transfers"
        }
        rows += TransfersFeedRow.SectionHeader(
            key = KEY_ACTIVE_STREAM,
            title = activeTitle,
            actionLabel = if (svcState.isStreamingPlayback) "Stop Proxy" else null,
        )
        if (svcState.activeTransfers.isEmpty()) {
            rows += TransfersFeedRow.EmptyNotice("empty_active", "No active uploads or downloads.")
        } else {
            svcState.activeTransfers.forEach { rows += TransfersFeedRow.ActiveRow(it) }
        }

        val history = TgPowerApp.instance.localDb.getTransferHistory(limit = 100)
        rows += TransfersFeedRow.SectionHeader(
            key = KEY_HISTORY,
            title = "Transfer History (${history.size})",
            actionLabel = if (history.isNotEmpty()) "Clear" else null,
        )
        if (history.isEmpty()) {
            rows += TransfersFeedRow.EmptyNotice("empty_history", "Completed and failed transfers appear here.")
        } else {
            history.forEach { rows += TransfersFeedRow.HistoryRow(it) }
        }
        transfersAdapter.submitList(rows)
    }

    private fun refreshSnifferFeed() {
        val b = _binding ?: return
        val db = TgPowerApp.instance.localDb
        val rules = db.getWatchlistRules(enabledOnly = false)
        val unwatchedOnly = b.chipSnifferUnwatchedOnly.isChecked
        val detections = db.getSnifferDetections(limit = 100, unwatchedOnly = unwatchedOnly)
        val unwatchedCount = db.countUnwatchedDetections()

        b.btnSegSniffer.text = if (unwatchedCount > 0) {
            "Watchlist & Sniffer ($unwatchedCount)"
        } else {
            "Watchlist & Sniffer"
        }

        val rows = mutableListOf<SnifferFeedRow>()
        rows += SnifferFeedRow.SectionHeader("rules_hdr", "Watchlist Rules (${rules.size})")
        if (rules.isEmpty()) {
            rows += SnifferFeedRow.EmptyNotice("empty_rules", "Tap + Add Rule to watch a channel for matching releases.")
        } else {
            rules.forEach { rows += SnifferFeedRow.RuleRow(it) }
        }

        rows += SnifferFeedRow.SectionHeader("det_hdr", "Sniffer Detections (${detections.size})")
        if (detections.isEmpty()) {
            rows += SnifferFeedRow.EmptyNotice("empty_det", "No matching releases detected yet.")
        } else {
            detections.forEach { rows += SnifferFeedRow.DetectionRow(it) }
        }
        snifferAdapter.submitList(rows)
    }

    private companion object {
        const val KEY_ACTIVE_STREAM = "hdr_active"
        const val KEY_HISTORY = "hdr_history"
    }
}
