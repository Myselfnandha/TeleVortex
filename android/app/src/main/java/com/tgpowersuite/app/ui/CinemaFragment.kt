package com.tgpowersuite.app.ui

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import androidx.core.widget.doAfterTextChanged
import androidx.fragment.app.Fragment
import androidx.fragment.app.activityViewModels
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.recyclerview.widget.LinearLayoutManager
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.snackbar.Snackbar
import com.tgpowersuite.app.R
import com.tgpowersuite.app.TgPowerApp
import com.tgpowersuite.app.core.CoreDialog
import com.tgpowersuite.app.core.CoreMessage
import com.tgpowersuite.app.data.ContinueWatchingEntry
import com.tgpowersuite.app.databinding.FragmentCinemaBinding
import com.tgpowersuite.app.service.PlaybackContext
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

class CinemaFragment : Fragment() {

    private var _binding: FragmentCinemaBinding? = null
    private val binding get() = _binding!!

    private val sessionVm: MainSessionViewModel by activityViewModels()

    private lateinit var feedAdapter: CinemaFeedAdapter

    private var selectedDialog: CoreDialog? = null
    private var continueItems: List<ContinueWatchingEntry> = emptyList()
    private val loadedMessages = mutableListOf<CoreMessage>()
    private var hasMoreMessages = false
    private var loadingPage = false
    private var searchJob: Job? = null

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?,
    ): View {
        _binding = FragmentCinemaBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)

        feedAdapter = CinemaFeedAdapter(
            scope = viewLifecycleOwner.lifecycleScope,
            onResumeContinue = ::resumeContinueWatching,
            onDismissContinue = ::confirmDismissContinueWatching,
            onStreamVideo = ::streamMessage,
            onDownloadVideo = ::downloadMessage,
            onLoadMore = { loadMediaFeed(reset = false) },
        )

        binding.rvCinemaFeed.apply {
            layoutManager = LinearLayoutManager(requireContext())
            adapter = feedAdapter
        }

        binding.btnCinemaSelectChat.setOnClickListener {
            val dialogs = sessionVm.dialogs.value
            if (dialogs.isEmpty()) {
                sessionVm.refreshDialogs(force = true)
                Snackbar.make(binding.root, "Loading chats...", Snackbar.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            AuthDialogs.showChatPickerDialog(
                context = requireContext(),
                dialogs = dialogs,
                title = "Select Channel or Chat",
            ) { chosen ->
                selectedDialog = chosen
                binding.btnCinemaSelectChat.text = "${chosen.title} ▾"
                loadMediaFeed(reset = true)
            }
        }

        binding.chipVideoOnly.setOnCheckedChangeListener { _, _ ->
            if (selectedDialog != null) {
                loadMediaFeed(reset = true)
            }
        }

        binding.etCinemaSearch.setOnEditorActionListener { _, actionId, _ ->
            if (actionId == EditorInfo.IME_ACTION_SEARCH) {
                searchJob?.cancel()
                loadMediaFeed(reset = true)
                true
            } else {
                false
            }
        }

        binding.etCinemaSearch.doAfterTextChanged {
            searchJob?.cancel()
            searchJob = viewLifecycleOwner.lifecycleScope.launch {
                delay(450L)
                if (selectedDialog != null) {
                    loadMediaFeed(reset = true)
                }
            }
        }

        val ctx = requireContext()
        binding.swipeCinema.setColorSchemeColors(
            ThemeManager.color(ctx, R.attr.suiteAccentPrimary),
            ThemeManager.color(ctx, R.attr.suiteAccentSecondary),
        )
        binding.swipeCinema.setProgressBackgroundColorSchemeColor(
            ThemeManager.color(ctx, R.attr.suiteSurfaceVariant),
        )
        binding.swipeCinema.setOnRefreshListener {
            refreshContinueWatching()
            if (sessionVm.dialogs.value.isEmpty()) {
                sessionVm.refreshDialogs(force = true)
            }
            if (selectedDialog != null) {
                loadMediaFeed(reset = true)
            } else {
                binding.swipeCinema.isRefreshing = false
            }
        }

        observeSessionState()
        refreshContinueWatching()
        setupBrowsePopular()
    }

    override fun onResume() {
        super.onResume()
        refreshContinueWatching()
    }

    override fun onDestroyView() {
        super.onDestroyView()
        searchJob?.cancel()
        _binding = null
    }

    private fun observeSessionState() {
        viewLifecycleOwner.lifecycleScope.launch {
            viewLifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch {
                    sessionVm.dialogs.collect { dialogs ->
                        if (dialogs.isNotEmpty() && selectedDialog == null) {
                            val defaultChat = dialogs.firstOrNull { it.kind == "channel" }
                                ?: dialogs.firstOrNull { it.kind == "group" }
                                ?: dialogs.first()
                            selectedDialog = defaultChat
                            binding.btnCinemaSelectChat.text = "${defaultChat.title} ▾"
                            loadMediaFeed(reset = true)
                        }
                    }
                }
                launch {
                    sessionVm.playbackSaved.collect {
                        refreshContinueWatching()
                    }
                }
            }
        }
    }

    private fun refreshContinueWatching() {
        continueItems = TgPowerApp.instance.localDb.getContinueWatching(limit = 30)
        rebuildFeed()
    }

    private fun loadMediaFeed(reset: Boolean) {
        val chat = selectedDialog ?: run {
            binding.swipeCinema.isRefreshing = false
            return
        }
        if (loadingPage && !reset) return
        loadingPage = true
        if (reset) {
            binding.swipeCinema.isRefreshing = true
        } else {
            rebuildFeed()
        }

        val offsetId = if (reset || loadedMessages.isEmpty()) 0L else loadedMessages.last().messageId
        val filter = if (binding.chipVideoOnly.isChecked) "video" else "media"
        val query = binding.etCinemaSearch.text?.toString()?.trim()?.takeIf { it.isNotEmpty() }

        viewLifecycleOwner.lifecycleScope.launch {
            val result = runCatching {
                val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                api.getMessages(
                    chatId = chat.chatId,
                    limit = PAGE_SIZE,
                    offsetId = offsetId,
                    filter = filter,
                    query = query,
                )
            }
            loadingPage = false
            val b = _binding ?: return@launch
            b.swipeCinema.isRefreshing = false

            result.onSuccess { batch ->
                val mediaOnly = batch.filter { it.media != null }
                if (reset) {
                    loadedMessages.clear()
                }
                val existingIds = loadedMessages.mapTo(HashSet()) { it.messageId }
                val fresh = mediaOnly.filter { existingIds.add(it.messageId) }
                loadedMessages.addAll(fresh)
                // Only show "Load Older Media" when a fresh page returned more than zero new items
                // AND we actually consumed new content. A page equal to PAGE_SIZE with zero fresh
                // items means we've reached the end.
                hasMoreMessages = fresh.isNotEmpty() && batch.size >= PAGE_SIZE
                rebuildFeed()
            }.onFailure { err ->
                Snackbar.make(b.root, err.message ?: "Failed to load media", Snackbar.LENGTH_LONG).show()
                rebuildFeed()
            }
        }
    }

    private fun rebuildFeed() {
        val b = _binding ?: return
        val rows = mutableListOf<CinemaFeedRow>()
        if (continueItems.isNotEmpty()) {
            rows += CinemaFeedRow.ContinueWatchingStrip(continueItems)
        }
        loadedMessages.forEach { rows += CinemaFeedRow.VideoRow(it) }
        if (hasMoreMessages && loadedMessages.isNotEmpty()) {
            rows += CinemaFeedRow.LoadMoreFooter(loading = loadingPage)
        }
        feedAdapter.submitList(rows)

        val noVideos = loadedMessages.isEmpty() && continueItems.isEmpty()
        b.cinemaEmptyState.visibility = if (noVideos && !b.swipeCinema.isRefreshing) View.VISIBLE else View.GONE
        b.tvCinemaEmptyMessage.text = if (selectedDialog == null) {
            "Select a channel or chat to browse streamable videos."
        } else {
            "No matching media found in ${selectedDialog?.title}."
        }
        // Show "Browse Popular Channels" only when no dialog has been chosen yet.
        b.btnCinemaBrowsePopular.visibility =
            if (selectedDialog == null && noVideos) View.VISIBLE else View.GONE
    }

    private fun setupBrowsePopular() {
        binding.btnCinemaBrowsePopular.setOnClickListener {
            val dialogs = sessionVm.dialogs.value
            if (dialogs.isEmpty()) {
                sessionVm.refreshDialogs(force = true)
                Snackbar.make(binding.root, "Loading chats...", Snackbar.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            // Prefer channels, then groups, then users.
            val popular = dialogs.firstOrNull { it.kind == "channel" }
                ?: dialogs.firstOrNull { it.kind == "group" }
                ?: dialogs.firstOrNull()
            if (popular != null) {
                selectedDialog = popular
                binding.btnCinemaSelectChat.text = "${popular.title} ▾"
                loadMediaFeed(reset = true)
            }
        }
    }

    private fun resumeContinueWatching(entry: ContinueWatchingEntry) {
        val host = activity as? MainPlaybackHost ?: return
        host.launchPlayback(
            playback = PlaybackContext(
                chatId = entry.chatId,
                messageId = entry.messageId,
                title = entry.title.ifBlank { entry.filename },
                filename = entry.filename,
                knownDurationMs = entry.durationMs,
            ),
            mimeType = null,
            resumePositionMs = entry.positionMs,
        )
    }

    private fun confirmDismissContinueWatching(entry: ContinueWatchingEntry) {
        MaterialAlertDialogBuilder(requireContext(), R.style.ThemeOverlay_TGPowerSuite_AlertDialog)
            .setTitle("Remove from Continue Watching?")
            .setMessage(entry.title.ifBlank { entry.filename })
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Remove") { _, _ ->
                TgPowerApp.instance.localDb.deleteContinueWatching(entry.chatId, entry.messageId)
                refreshContinueWatching()
            }
            .show()
    }

    private fun streamMessage(msg: CoreMessage) {
        val media = msg.media ?: return
        val host = activity as? MainPlaybackHost ?: return
        val existingResume = TgPowerApp.instance.localDb
            .getContinueWatchingEntry(msg.chatId, msg.messageId)?.positionMs ?: 0L
        val title = media.filename.ifBlank { msg.text.take(60).ifBlank { "Video #${msg.messageId}" } }
        host.launchPlayback(
            playback = PlaybackContext(
                chatId = msg.chatId,
                messageId = msg.messageId,
                title = title,
                filename = media.filename,
                knownDurationMs = media.durationSecs.toLong() * 1000L,
            ),
            mimeType = media.mimeType,
            resumePositionMs = existingResume,
        )
    }

    private fun downloadMessage(msg: CoreMessage) {
        val media = msg.media ?: return
        val host = activity as? MainPlaybackHost ?: return
        host.enqueueDownload(
            chatId = msg.chatId,
            messageId = msg.messageId,
            filename = media.filename,
            mimeType = media.mimeType,
            sizeBytes = media.sizeBytes,
        )
    }

    private companion object {
        const val PAGE_SIZE = 35
    }
}
