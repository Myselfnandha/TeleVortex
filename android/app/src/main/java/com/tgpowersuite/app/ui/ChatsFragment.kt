package com.tgpowersuite.app.ui

import android.os.Bundle
import android.text.TextUtils
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import androidx.appcompat.app.AlertDialog
import androidx.core.widget.doAfterTextChanged
import androidx.fragment.app.Fragment
import androidx.fragment.app.activityViewModels
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.recyclerview.widget.LinearLayoutManager
import com.google.android.material.snackbar.Snackbar
import com.tgpowersuite.app.R
import com.tgpowersuite.app.TgPowerApp
import com.tgpowersuite.app.core.CoreDialog
import com.tgpowersuite.app.core.CoreMedia
import com.tgpowersuite.app.core.CoreMessage
import com.tgpowersuite.app.databinding.FragmentChatsBinding
import com.tgpowersuite.app.service.PlaybackContext
import kotlinx.coroutines.launch

class ChatsFragment : Fragment() {

    private var _binding: FragmentChatsBinding? = null
    private val binding get() = _binding!!

    private val sessionVm: MainSessionViewModel by activityViewModels()

    private lateinit var dialogAdapter: DialogAdapter
    private lateinit var messageAdapter: ChatMessageAdapter

    private var activeChat: CoreDialog? = null
    private val threadMessages = mutableListOf<CoreMessage>()
    private var hasMoreOlder = false
    private var isLoadingMessages = false
    private var isServerSearchActive = false
    private var threadSearchQuery: String? = null

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?,
    ): View {
        _binding = FragmentChatsBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)

        dialogAdapter = DialogAdapter { chosen ->
            openThread(chosen)
        }
        binding.rvDialogs.layoutManager = LinearLayoutManager(requireContext())
        binding.rvDialogs.adapter = dialogAdapter

        messageAdapter = ChatMessageAdapter(
            scope = viewLifecycleOwner.lifecycleScope,
            onStreamMedia = ::streamInlineMedia,
            onDownloadMedia = ::downloadInlineMedia,
            onOpenUrl = { url -> UiFormatters.openExternalUrl(requireContext(), url) },
        )
        binding.rvThreadMessages.layoutManager = LinearLayoutManager(requireContext()).apply {
            stackFromEnd = true
        }
        binding.rvThreadMessages.adapter = messageAdapter

        binding.etChatSearch.doAfterTextChanged { applyDialogFilters() }
        binding.etChatSearch.setOnEditorActionListener { _, actionId, _ ->
            if (actionId == EditorInfo.IME_ACTION_SEARCH) {
                searchDialogsOnServerIfNeeded()
                true
            } else {
                false
            }
        }
        binding.chipGroupChatKind.setOnCheckedStateChangeListener { _, _ -> applyDialogFilters() }

        val ctx = requireContext()
        binding.swipeDialogs.setColorSchemeColors(
            ThemeManager.color(ctx, R.attr.suiteAccentPrimary),
            ThemeManager.color(ctx, R.attr.suiteAccentSecondary),
        )
        binding.swipeDialogs.setProgressBackgroundColorSchemeColor(
            ThemeManager.color(ctx, R.attr.suiteSurfaceVariant),
        )
        binding.swipeDialogs.setOnRefreshListener {
            sessionVm.refreshDialogs(force = true)
        }

        binding.btnThreadBack.setOnClickListener { closeThread() }
        binding.btnThreadRefresh.setOnClickListener {
            if (activeChat != null) {
                loadMessages(reset = true)
            }
        }
        binding.btnThreadSearch.setOnClickListener { showThreadSearchDialog() }
        binding.btnThreadLoadOlder.setOnClickListener {
            loadMessages(reset = false)
        }
        binding.btnQuickSend.setOnClickListener { sendQuickMessage() }

        observeViewModel()
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }

    fun handleBackPressed(): Boolean {
        val b = _binding ?: return false
        if (b.chatsThreadPane.visibility == View.VISIBLE) {
            closeThread()
            return true
        }
        return false
    }

    private fun observeViewModel() {
        viewLifecycleOwner.lifecycleScope.launch {
            viewLifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch {
                    sessionVm.dialogs.collect {
                        applyDialogFilters()
                    }
                }
                launch {
                    sessionVm.dialogsLoading.collect { loading ->
                        _binding?.swipeDialogs?.isRefreshing = loading
                    }
                }
            }
        }
    }

    private fun applyDialogFilters() {
        // Don't clobber an active server search result with the full dialog list.
        if (isServerSearchActive) return@applyDialogFilters

        val b = _binding ?: return
        val all = sessionVm.dialogs.value
        val q = b.etChatSearch.text?.toString()?.trim().orEmpty()
        val checkedChipId = b.chipGroupChatKind.checkedChipId

        val filtered = all.filter { dlg ->
            val kindOk = when (checkedChipId) {
                R.id.chipKindChannel -> dlg.kind == "channel"
                R.id.chipKindGroup -> dlg.kind == "group"
                R.id.chipKindUser -> dlg.kind == "user" || dlg.kind == MainSessionViewModel.KIND_SAVED_MESSAGES
                else -> true
            }
            if (!kindOk) return@filter false
            if (q.isEmpty()) return@filter true
            dlg.title.contains(q, ignoreCase = true) ||
                (dlg.username?.contains(q, ignoreCase = true) == true)
        }

        dialogAdapter.submitList(filtered)
        val loading = sessionVm.dialogsLoading.value
        b.tvDialogsEmpty.visibility = if (filtered.isEmpty() && !loading) View.VISIBLE else View.GONE
    }

    private fun searchDialogsOnServerIfNeeded() {
        val q = binding.etChatSearch.text?.toString()?.trim().orEmpty()
        if (q.isEmpty()) {
            sessionVm.refreshDialogs(force = true)
            return
        }
        binding.swipeDialogs.isRefreshing = true
        // Mark this as an active server search so observeViewModel won't clobber the results.
        isServerSearchActive = true
        viewLifecycleOwner.lifecycleScope.launch {
            val res = runCatching {
                val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                api.getDialogs(limit = 100, query = q)
            }
            val b = _binding ?: return@launch
            b.swipeDialogs.isRefreshing = false
            res.onSuccess { matches ->
                dialogAdapter.submitList(matches)
                b.tvDialogsEmpty.visibility = if (matches.isEmpty()) View.VISIBLE else View.GONE
                isServerSearchActive = false
            }
            res.onFailure { err ->
                isServerSearchActive = false
                Snackbar.make(b.root, err.message ?: "Dialog search failed", Snackbar.LENGTH_SHORT).show()
            }
        }
    }

    private fun openThread(dialog: CoreDialog) {
        activeChat = dialog
        threadMessages.clear()
        hasMoreOlder = false
        messageAdapter.submitList(emptyList())

        binding.chatsDialogPane.visibility = View.GONE
        binding.chatsThreadPane.visibility = View.VISIBLE
        binding.tvThreadTitle.text = dialog.title
        binding.tvThreadSubtitle.text = buildString {
            val kindLabel = when (dialog.kind) {
                MainSessionViewModel.KIND_SAVED_MESSAGES -> "Saved Messages"
                "channel" -> "Channel"
                "group" -> "Group"
                else -> "User"
            }
            append(kindLabel)
            if (!dialog.username.isNullOrBlank()) {
                append(" • @").append(dialog.username)
            }
        }
        binding.btnThreadLoadOlder.visibility = View.GONE
        loadMessages(reset = true)
    }

    private fun closeThread() {
        activeChat = null
        binding.chatsThreadPane.visibility = View.GONE
        binding.chatsDialogPane.visibility = View.VISIBLE
    }

    private fun loadMessages(reset: Boolean) {
        val chat = activeChat ?: return
        if (isLoadingMessages && !reset) return
        isLoadingMessages = true

        val offsetId = if (reset || threadMessages.isEmpty()) {
            0L
        } else {
            threadMessages.first().messageId
        }

        if (reset) {
            binding.progressThread.visibility = View.VISIBLE
            binding.tvThreadEmpty.visibility = View.GONE
        } else {
            binding.btnThreadLoadOlder.isEnabled = false
            binding.btnThreadLoadOlder.text = "Loading older..."
        }

        viewLifecycleOwner.lifecycleScope.launch {
            val res = runCatching {
                val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                api.getMessages(
                    chatId = chat.chatId,
                    limit = THREAD_PAGE_SIZE,
                    offsetId = offsetId,
                    filter = "all",
                )
            }
            isLoadingMessages = false
            val b = _binding ?: return@launch
            b.progressThread.visibility = View.GONE
            b.btnThreadLoadOlder.isEnabled = true
            b.btnThreadLoadOlder.text = "Load Older Messages"

            res.onSuccess { batch ->
                // API returns newest -> oldest; sort ascending by messageId for chat timeline
                val ascending = batch.sortedBy { it.messageId }
                if (reset) {
                    threadMessages.clear()
                    threadMessages.addAll(ascending)
                    hasMoreOlder = batch.size >= THREAD_PAGE_SIZE
                    messageAdapter.submitList(threadMessages.toList()) {
                        if (threadMessages.isNotEmpty()) {
                            b.rvThreadMessages.scrollToPosition(threadMessages.lastIndex)
                        }
                    }
                } else {
                    val existingIds = threadMessages.mapTo(HashSet()) { it.messageId }
                    val olderUnique = ascending.filter { existingIds.add(it.messageId) }
                    if (olderUnique.isNotEmpty()) {
                        threadMessages.addAll(0, olderUnique)
                    }
                    hasMoreOlder = batch.size >= THREAD_PAGE_SIZE && olderUnique.isNotEmpty()
                    messageAdapter.submitList(threadMessages.toList()) {
                        if (olderUnique.isNotEmpty()) {
                            (b.rvThreadMessages.layoutManager as? LinearLayoutManager)
                                ?.scrollToPositionWithOffset(olderUnique.size, 0)
                        }
                    }
                }

                b.btnThreadLoadOlder.visibility = if (hasMoreOlder) View.VISIBLE else View.GONE
                b.tvThreadEmpty.visibility = if (threadMessages.isEmpty()) View.VISIBLE else View.GONE
            }.onFailure { err ->
                Snackbar.make(b.root, err.message ?: "Failed to load messages", Snackbar.LENGTH_LONG).show()
            }
        }
    }

    private fun showThreadSearchDialog() {
        val input = EditText(requireContext()).apply {
            hint = "Search messages..."
            inputType = android.text.InputType.TYPE_CLASS_TEXT
            setSingleLine(true)
        }
        val dialog = AlertDialog.Builder(requireContext(), R.style.ThemeOverlay_TGPowerSuite_AlertDialog)
            .setTitle("Search Messages")
            .setView(input)
            .setPositiveButton("Search") { _, _ ->
                val q = input.text.toString().trim()
                threadSearchQuery = if (q.isEmpty()) null else q
                applyThreadMessageFilter()
            }
            .setNegativeButton("Clear") { _, _ ->
                threadSearchQuery = null
                input.setText("")
                applyThreadMessageFilter()
            }
            .setNeutralButton("Cancel", null)
            .create()
        dialog.show()
    }

    private fun applyThreadMessageFilter() {
        val b = _binding ?: return
        val q = threadSearchQuery
        if (q == null || q.isEmpty()) {
            messageAdapter.submitList(threadMessages)
            b.tvThreadEmpty.visibility = if (threadMessages.isEmpty()) View.VISIBLE else View.GONE
            return
        }
        val filtered = threadMessages.filter {
            it.text.contains(q, ignoreCase = true) ||
                it.senderName.contains(q, ignoreCase = true)
        }
        messageAdapter.submitList(filtered)
        b.tvThreadEmpty.visibility = if (filtered.isEmpty()) View.VISIBLE else View.GONE
    }

    private fun sendQuickMessage() {
        val chat = activeChat ?: return
        val text = binding.etQuickMessage.text?.toString()?.trim().orEmpty()
        if (text.isEmpty()) return

        binding.btnQuickSend.isEnabled = false
        viewLifecycleOwner.lifecycleScope.launch {
            val res = runCatching {
                val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                val sent = api.sendMessage(chatId = chat.chatId, text = text)
                val latest = api.getMessages(chatId = chat.chatId, limit = 10, offsetId = 0L)
                sent to latest
            }
            val b = _binding ?: return@launch
            b.btnQuickSend.isEnabled = true

            res.onSuccess { (sent, _) ->
                b.etQuickMessage.setText("")
                val newMsgId = sent.messageId
                val existingIds = threadMessages.mapTo(HashSet()) { it.messageId }
                if (existingIds.add(newMsgId)) {
                    val newMsg = CoreMessage(
                        messageId = newMsgId,
                        chatId = chat.chatId,
                        date = System.currentTimeMillis() / 1000,
                        senderName = "",
                        text = text,
                        links = emptyList(),
                        media = null,
                    )
                    threadMessages.add(newMsg)
                    messageAdapter.submitList(threadMessages.toList()) {
                        b.rvThreadMessages.scrollToPosition(threadMessages.lastIndex)
                    }
                    b.tvThreadEmpty.visibility = View.GONE
                } else {
                    loadMessages(reset = true)
                }
            }.onFailure { err ->
                Snackbar.make(b.root, err.message ?: "Failed to send message", Snackbar.LENGTH_LONG).show()
            }
        }
    }

    private fun streamInlineMedia(msg: CoreMessage, media: CoreMedia) {
        val host = activity as? MainPlaybackHost ?: return
        val existingPos = TgPowerApp.instance.localDb
            .getContinueWatchingEntry(msg.chatId, msg.messageId)?.positionMs ?: 0L
        host.launchPlayback(
            playback = PlaybackContext(
                chatId = msg.chatId,
                messageId = msg.messageId,
                title = media.filename,
                filename = media.filename,
                knownDurationMs = media.durationSecs.toLong() * 1000L,
            ),
            mimeType = media.mimeType,
            resumePositionMs = existingPos,
        )
    }

    private fun downloadInlineMedia(msg: CoreMessage, media: CoreMedia) {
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
        const val THREAD_PAGE_SIZE = 40
    }
}
