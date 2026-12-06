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

        binding.rvCinemaMessages.apply {
            layoutManager = LinearLayoutManager(requireContext())
            adapter = feedAdapter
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

        binding.btnCinemaSend.setOnClickListener {
            val text = binding.etCinemaMessage.text?.toString()?.trim()
            if (text.isNullOrBlank() || selectedDialog == null) return@setOnClickListener
            sendMessage(text)
            binding.etCinemaMessage.setText("")
        }

        val ctx = requireContext()
        // Pinned bar: show when a dialog is selected
        observeSessionState()
        refreshContinueWatching()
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
                            binding.cinemaHeaderTitle.text = defaultChat.title
                            binding.cinemaHeaderStatus.text = "${defaultChat.kind} • ${defaultChat.chatId}"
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
        val chat = selectedDialog ?: run { return }
        if (loadingPage && !reset) return
        loadingPage = true
        if (reset) {
            binding.cinemaPinnedBar.visibility = View.VISIBLE
            binding.cinemaPinnedText.text = "Media feed ready for ${chat.title}"
        }

        val offsetId = if (reset || loadedMessages.isEmpty()) 0L else loadedMessages.last().messageId
        val query = binding.etCinemaSearch.text?.toString()?.trim()?.takeIf { it.isNotEmpty() }

        viewLifecycleOwner.lifecycleScope.launch {
            val result = runCatching {
                val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                api.getMessages(
                    chatId = chat.chatId,
                    limit = 35,
                    offsetId = offsetId,
                    filter = "media",
                    query = query,
                )
            }
            loadingPage = false
            val b = _binding ?: return@launch

            result.onSuccess { batch ->
                val mediaOnly = batch.filter { it.media != null }
                if (reset) {
                    loadedMessages.clear()
                }
                val existingIds = loadedMessages.mapTo(HashSet()) { it.messageId }
                val fresh = mediaOnly.filter { existingIds.add(it.messageId) }
                loadedMessages.addAll(fresh)
                hasMoreMessages = fresh.isNotEmpty() && batch.size >= 35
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
        b.cinemaThreadEmpty.visibility = if (noVideos) View.VISIBLE else View.GONE
    }

    private fun sendMessage(text: String) {
        val chat = selectedDialog ?: return
        viewLifecycleOwner.lifecycleScope.launch {
            val result = runCatching {
                val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                api.sendMessage(chatId = chat.chatId, text = text)
            }
            val b = _binding ?: return@launch
            result.onSuccess {
                // Message sent; reload feed to show it
                loadMediaFeed(reset = true)
            }.onFailure { err ->
                Snackbar.make(b.root, err.message ?: "Failed to send", Snackbar.LENGTH_LONG).show()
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
