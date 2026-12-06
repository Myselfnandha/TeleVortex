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

    private var selectedUploadChat: CoreDialog? = null
    private var previousActiveCount = 0
    private var isUploadMode = true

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

        binding.rvTransfers.layoutManager = LinearLayoutManager(requireContext())
        binding.rvTransfers.adapter = transfersAdapter

        // Upload / Download mode toggle
        binding.toggleTransferMode.addOnButtonCheckedListener { _, checkedId, isChecked ->
            if (!isChecked) return@addOnButtonCheckedListener
            isUploadMode = checkedId == R.id.btnTransferModeUpload
            binding.panelTransferUpload.visibility = if (isUploadMode) View.VISIBLE else View.GONE
            binding.panelTransferDownload.visibility = if (isUploadMode) View.GONE else View.VISIBLE
        }

        // Target chat chip
        binding.chipTransferTargetChat.setOnClickListener {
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
                binding.chipTransferTargetChat.text = chosen.title
            }
        }

        binding.btnPickSingleFile.setOnClickListener {
            pickSingleDocLauncher.launch(arrayOf("*/*"))
        }

        binding.btnPickMultipleFiles.setOnClickListener {
            pickMultipleDocsLauncher.launch(arrayOf("*/*"))
        }

        // Download queue
        binding.btnQueueDownload.setOnClickListener {
            val link = binding.etDownloadLink.text?.toString()?.trim()
            if (link.isNullOrBlank()) {
                Snackbar.make(binding.root, "Paste a t.me/ link or message ID", Snackbar.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            val appContext = requireContext().applicationContext
            StreamingForegroundService.enqueueDownload(
                context = appContext,
                link = link,
            )
            binding.etDownloadLink.setText("")
            Snackbar.make(binding.root, "Download queued", Snackbar.LENGTH_SHORT).show()
        }

        val ctx = requireContext()
        val accentColors = intArrayOf(
            ThemeManager.color(ctx, R.attr.suiteAccentPrimary),
            ThemeManager.color(ctx, R.attr.suiteAccentSecondary),
        )
        binding.btnPauseAll.setOnClickListener {
            StreamingForegroundService.pauseAllTransfers(requireContext())
            Snackbar.make(binding.root, "All transfers paused", Snackbar.LENGTH_SHORT).show()
        }
        binding.btnClearHistory.setOnClickListener {
            MaterialAlertDialogBuilder(requireContext(), R.style.ThemeOverlay_TGPowerSuite_AlertDialog)
                .setTitle("Clear Transfer History?")
                .setMessage("Removes completed and failed records from local history.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Clear") { _, _ ->
                    TgPowerApp.instance.localDb.clearTransferHistory()
                    refreshTransfersFeed()
                }
                .show()
        }

        observeState()
        refreshTransfersFeed()
    }

    override fun onResume() {
        super.onResume()
        refreshTransfersFeed()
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
                            binding.chipTransferTargetChat.text = saved.title
                        }
                    }
                }

                launch {
                    StreamingForegroundService.state.collect { svcState ->
                        val count = svcState.activeTransfers.size
                        if (count < previousActiveCount) {
                            UiFormatters.pruneOldUploadStagingFiles(
                                requireContext(),
                                svcState.activeTransfers,
                            )
                        }
                        previousActiveCount = count
                        refreshTransfersFeed(svcState)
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

    private companion object {
        const val KEY_ACTIVE_STREAM = "hdr_active"
        const val KEY_HISTORY = "hdr_history"
    }
}
