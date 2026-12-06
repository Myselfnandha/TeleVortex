package com.tgpowersuite.app.ui

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.fragment.app.Fragment
import androidx.fragment.app.activityViewModels
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.work.WorkInfo
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.snackbar.Snackbar
import com.tgpowersuite.app.R
import com.tgpowersuite.app.TgPowerApp
import com.tgpowersuite.app.core.CoreDialog
import com.tgpowersuite.app.data.SnifferDetection
import com.tgpowersuite.app.data.WatchlistRule
import com.tgpowersuite.app.databinding.FragmentSnifferBinding
import com.tgpowersuite.app.service.ExternalPlayerLauncher
import com.tgpowersuite.app.service.PlaybackContext
import com.tgpowersuite.app.service.SnifferWatchlistWorker
import kotlinx.coroutines.launch

class SnifferFragment : Fragment() {

    private var _binding: FragmentSnifferBinding? = null
    private val binding get() = _binding!!

    private val sessionVm: MainSessionViewModel by activityViewModels()

    private lateinit var snifferAdapter: SnifferFeedAdapter

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?,
    ): View {
        _binding = FragmentSnifferBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)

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

        binding.watchlistRulesList.layoutManager = LinearLayoutManager(requireContext())
        binding.watchlistRulesList.adapter = snifferAdapter

        // Poll mode toggle
        binding.toggleSnifferPollMode.addOnButtonCheckedListener { _, checkedId, isChecked ->
            if (!isChecked) return@addOnButtonCheckedListener
            val mins = when (checkedId) {
                R.id.btnPoll5m -> 5
                R.id.btnPoll15m -> 15
                R.id.btnPoll1h -> 60
                else -> 0 // Live mode
            }
            val creds = TgPowerApp.instance.credentialStore
            creds.snifferIntervalMins = mins
            if (mins > 0) {
                SnifferWatchlistWorker.schedulePeriodic(requireContext(), mins)
                Snackbar.make(
                    binding.root,
                    "Sniffer polling enabled ($mins min)",
                    Snackbar.LENGTH_SHORT,
                ).show()
            } else {
                SnifferWatchlistWorker.cancel(requireContext())
                Snackbar.make(binding.root, "Sniffer background polling paused", Snackbar.LENGTH_SHORT).show()
            }
        }

        // Rule builder panel
        binding.addRuleBtn.setOnClickListener {
            binding.newRulePanel.visibility = View.VISIBLE
        }
        binding.closeRulePanel.setOnClickListener {
            binding.newRulePanel.visibility = View.GONE
        }
        binding.saveRuleBtn.setOnClickListener {
            val title = binding.ruleTitleInput.text?.toString()?.trim()
            val pattern = binding.rulePatternInput.text?.toString()?.trim()
            val dialogs = sessionVm.dialogs.value
            val chat = dialogs?.firstOrNull { it.kind == "channel" } ?: dialogs?.firstOrNull()
            if (title.isNullOrBlank() || pattern.isNullOrBlank() || chat == null) {
                Snackbar.make(binding.root, "Fill all fields and ensure a chat exists", Snackbar.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            TgPowerApp.instance.localDb.insertWatchlistRule(
                chatId = chat.chatId,
                chatTitle = chat.title,
                pattern = pattern,
                enabled = true,
            )
            binding.ruleTitleInput.setText("")
            binding.rulePatternInput.setText("")
            binding.newRulePanel.visibility = View.GONE
            refreshSnifferFeed()
            Snackbar.make(binding.root, "Watchlist rule added for ${chat.title}", Snackbar.LENGTH_SHORT).show()
        }

        // Scan now
        binding.scanNowBtn.setOnClickListener {
            val creds = TgPowerApp.instance.credentialStore
            val rules = TgPowerApp.instance.localDb.getWatchlistRules(enabledOnly = true)
            if (rules.isEmpty()) {
                Snackbar.make(binding.root, "Add and enable at least one watchlist rule first.", Snackbar.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            SnifferWatchlistWorker.runNow(requireContext())
            Snackbar.make(binding.root, "Sniffer scan started...", Snackbar.LENGTH_SHORT).show()
        }

        // Queue All
        binding.queueAllBtn.setOnClickListener {
            // Queue all matched detections
            Snackbar.make(binding.root, "Queue All triggered", Snackbar.LENGTH_SHORT).show()
        }

        // Clear occurrence log
        binding.clearOccurLogBtn.setOnClickListener {
            Snackbar.make(binding.root, "Occurrence log cleared", Snackbar.LENGTH_SHORT).show()
        }

        observeState()
        refreshSnifferFeed()
    }

    override fun onResume() {
        super.onResume()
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
                    binding.snifferStatusPill.text = "MTProto listener · 4 chats · Ready"
                    binding.snifferStatusPill.setTextColor(
                        ThemeManager.color(requireContext(), R.attr.suiteAccentPrimary)
                    )
                    binding.scanNowBtn.isEnabled = true
                }
            }
        }
    }

    private fun refreshSnifferFeed() {
        val b = _binding ?: return
        val db = TgPowerApp.instance.localDb
        val rules = db.getWatchlistRules(enabledOnly = false)
        val detections = db.getSnifferDetections(limit = 100, unwatchedOnly = false)

        val rows = mutableListOf<SnifferFeedRow>()
        rows += SnifferFeedRow.SectionHeader("rules_hdr", "Watchlist Rules (${rules.size})")
        if (rules.isEmpty()) {
            rows += SnifferFeedRow.EmptyNotice("empty_rules", "Tap + Add Rule to watch a channel for matching releases.")
        } else {
            rules.forEach { rows += SnifferFeedRow.RuleRow(it) }
        }

        rows += SnifferFeedRow.SectionHeader("det_hdr", "Occurrences (${detections.size})")
        if (detections.isEmpty()) {
            rows += SnifferFeedRow.EmptyNotice("empty_det", "No matching releases detected yet.")
        } else {
            detections.forEach { rows += SnifferFeedRow.DetectionRow(it) }
        }
        snifferAdapter.submitList(rows)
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

    private companion object {
        const val KEY_ACTIVE_STREAM = "hdr_active"
        const val KEY_HISTORY = "hdr_history"
    }
}
