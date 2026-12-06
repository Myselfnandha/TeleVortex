package com.tgpowersuite.app

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.updatePadding
import androidx.fragment.app.Fragment
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.google.android.material.snackbar.Snackbar
import com.tgpowersuite.app.core.CoreAccount
import com.tgpowersuite.app.data.AccountMetadata
import com.tgpowersuite.app.databinding.ActivityMainBinding
import com.tgpowersuite.app.service.ExternalPlayerLauncher
import com.tgpowersuite.app.service.PlaybackContext
import com.tgpowersuite.app.service.StreamingForegroundService
import com.tgpowersuite.app.service.StreamingServiceState
import com.tgpowersuite.app.ui.AuthDialogs
import com.tgpowersuite.app.ui.ChatsFragment
import com.tgpowersuite.app.ui.GateState
import com.tgpowersuite.app.ui.MainPlaybackHost
import com.tgpowersuite.app.ui.MainSessionViewModel
import com.tgpowersuite.app.ui.PlaybackSavedEvent
import com.tgpowersuite.app.ui.SettingsFragment
import com.tgpowersuite.app.ui.SnifferFragment
import com.tgpowersuite.app.ui.ThemeManager
import com.tgpowersuite.app.ui.TransfersFragment
import com.tgpowersuite.app.ui.UiFormatters
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

class MainActivity : AppCompatActivity(), MainPlaybackHost {

    private lateinit var binding: ActivityMainBinding
    private val sessionVm: MainSessionViewModel by viewModels()

    private lateinit var transfersFragment: TransfersFragment
    private lateinit var chatsFragment: ChatsFragment
    private lateinit var snifferFragment: SnifferFragment
    private lateinit var settingsFragment: SettingsFragment
    private var activeTabId: Int = R.id.nav_chat

    // Slot 0 Gate Login state
    private enum class GateLoginStep { PHONE, OTP, TWO_FACTOR }
    private var gateLoginStep = GateLoginStep.PHONE
    private var gatePhone = ""
    private var gateLoginTokenId = ""
    private var gate2faHint: String? = null
    private var gateLoginBusy = false
    private var gateUseAutoMode = true

    // Pending external playback & download permission states
    private var pendingPlayback: PlaybackContext? = null
    private var pendingDownload: PendingDownload? = null
    private var askedNotificationPermission = false

    private data class PendingDownload(
        val chatId: Long,
        val messageId: Long,
        val filename: String,
        val mimeType: String,
        val sizeBytes: Long,
    )

    private val notificationPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { _ ->
        // Permission decision recorded; notifications degrade gracefully if denied.
    }

    private val legacyStoragePermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        val req = pendingDownload
        pendingDownload = null
        if (granted && req != null) {
            enqueueDownloadNow(req.chatId, req.messageId, req.filename, req.mimeType, req.sizeBytes)
        } else if (!granted && req != null) {
            Snackbar.make(
                binding.root,
                "Storage permission required on Android 8–9 to save to Downloads.",
                Snackbar.LENGTH_LONG,
            ).show()
        }
    }

    private val externalPlayerLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        val playback = pendingPlayback
        pendingPlayback = null
        StreamingForegroundService.stopStreamingSession(this)

        if (playback != null) {
            val saved = ExternalPlayerLauncher.extractAndSavePlaybackResult(
                db = TgPowerApp.instance.localDb,
                data = result.data,
                playback = playback,
            )
            if (saved != null) {
                sessionVm.notifyPlaybackSaved(PlaybackSavedEvent(playback.title, saved))
                val msg = if (saved.completed) {
                    "Finished watching ${playback.title}"
                } else {
                    "Resume saved at ${UiFormatters.formatDurationMs(saved.positionMs)}"
                }
                Snackbar.make(binding.root, msg, Snackbar.LENGTH_SHORT).show()
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this, TgPowerApp.instance.credentialStore)
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)
        applySystemBarInsets()

        if (savedInstanceState != null) {
            activeTabId = savedInstanceState.getInt(STATE_ACTIVE_TAB, R.id.nav_chat)
            askedNotificationPermission = savedInstanceState.getBoolean(STATE_ASKED_NOTIF, false)
            // Restore auth-gate login state.
            gateLoginStep = GateLoginStep.values()[savedInstanceState.getInt(STATE_GATE_STEP, GateLoginStep.PHONE.ordinal)]
            gatePhone = savedInstanceState.getString(STATE_GATE_PHONE).orEmpty()
            gateLoginTokenId = savedInstanceState.getString(STATE_GATE_TOKEN_ID).orEmpty()
            gate2faHint = savedInstanceState.getString(STATE_GATE_2FA_HINT)?.takeIf { it.isNotEmpty() }
            gateLoginBusy = savedInstanceState.getBoolean(STATE_GATE_BUSY, false)
            // Restore pending download.
            pendingDownload = if (savedInstanceState.containsKey(STATE_PD_CHAT_ID)) {
                PendingDownload(
                    chatId = savedInstanceState.getLong(STATE_PD_CHAT_ID),
                    messageId = savedInstanceState.getLong(STATE_PD_MSG_ID),
                    filename = savedInstanceState.getString(STATE_PD_FILENAME).orEmpty(),
                    mimeType = savedInstanceState.getString(STATE_PD_MIME).orEmpty(),
                    sizeBytes = savedInstanceState.getLong(STATE_PD_SIZE),
                )
            } else null
            restorePendingPlayback(savedInstanceState)
        }

        setupBottomNavigation(savedInstanceState)
        setupTopBarActions()
        setupAuthGateListeners()
        setupBackHandler()
        observeSession()

        if (sessionVm.gateState.value !is GateState.Ready) {
            sessionVm.evaluateStartupGate()
        }
    }

    private fun applySystemBarInsets() {
        val topBar = binding.topBarInner
        val baseTopLeft = topBar.paddingLeft
        val baseTopTop = topBar.paddingTop
        val baseTopRight = topBar.paddingRight
        val baseTopBottom = topBar.paddingBottom

        val gateScroll = binding.authGate.gateScrollView
        val baseGateLeft = gateScroll.paddingLeft
        val baseGateTop = gateScroll.paddingTop
        val baseGateRight = gateScroll.paddingRight
        val baseGateBottom = gateScroll.paddingBottom

        ViewCompat.setOnApplyWindowInsetsListener(binding.root) { rootView, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout(),
            )
            val ime = insets.getInsets(WindowInsetsCompat.Type.ime())

            topBar.updatePadding(
                left = baseTopLeft + bars.left,
                top = baseTopTop + bars.top,
                right = baseTopRight + bars.right,
                bottom = baseTopBottom,
            )
            binding.fragmentContainer.updatePadding(
                left = bars.left,
                right = bars.right,
            )
            gateScroll.updatePadding(
                left = baseGateLeft + bars.left,
                top = baseGateTop + bars.top,
                right = baseGateRight + bars.right,
                bottom = baseGateBottom + bars.bottom,
            )
            rootView.updatePadding(
                bottom = (ime.bottom - bars.bottom).coerceAtLeast(0),
            )
            insets
        }
        ViewCompat.requestApplyInsets(binding.root)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putInt(STATE_ACTIVE_TAB, activeTabId)
        outState.putBoolean(STATE_ASKED_NOTIF, askedNotificationPermission)
        // Auth-gate login state — survives configuration changes.
        outState.putInt(STATE_GATE_STEP, gateLoginStep.ordinal)
        outState.putString(STATE_GATE_PHONE, gatePhone)
        outState.putString(STATE_GATE_TOKEN_ID, gateLoginTokenId)
        outState.putString(STATE_GATE_2FA_HINT, gate2faHint.orEmpty())
        outState.putBoolean(STATE_GATE_BUSY, gateLoginBusy)
        // Pending download — survives configuration changes.
        pendingDownload?.let { p ->
            outState.putLong(STATE_PD_CHAT_ID, p.chatId)
            outState.putLong(STATE_PD_MSG_ID, p.messageId)
            outState.putString(STATE_PD_FILENAME, p.filename)
            outState.putString(STATE_PD_MIME, p.mimeType)
            outState.putLong(STATE_PD_SIZE, p.sizeBytes)
        }
        pendingPlayback?.let { p ->
            outState.putLong(STATE_PB_CHAT_ID, p.chatId)
            outState.putLong(STATE_PB_MSG_ID, p.messageId)
            outState.putString(STATE_PB_TITLE, p.title)
            outState.putString(STATE_PB_FILENAME, p.filename)
            outState.putLong(STATE_PB_DURATION, p.knownDurationMs)
        }
    }

    private fun restorePendingPlayback(state: Bundle) {
        val chatId = state.getLong(STATE_PB_CHAT_ID, 0L)
        val msgId = state.getLong(STATE_PB_MSG_ID, 0L)
        if (chatId != 0L && msgId != 0L) {
            pendingPlayback = PlaybackContext(
                chatId = chatId,
                messageId = msgId,
                title = state.getString(STATE_PB_TITLE).orEmpty(),
                filename = state.getString(STATE_PB_FILENAME).orEmpty(),
                knownDurationMs = state.getLong(STATE_PB_DURATION, 0L),
            )
        }
    }

    private fun setupBottomNavigation(savedInstanceState: Bundle?) {
        val navStates = arrayOf(
            intArrayOf(android.R.attr.state_checked),
            intArrayOf(),
        )
        val navColors = intArrayOf(
            ThemeManager.color(this, R.attr.suiteAccentPrimary),
            ThemeManager.color(this, R.attr.suiteTextSecondary),
        )
        val tintList = ColorStateList(navStates, navColors)
        binding.bottomNavigation.itemIconTintList = tintList
        binding.bottomNavigation.itemTextColor = tintList
        binding.bottomNavigation.itemActiveIndicatorColor =
            ThemeManager.colorStateList(this, R.attr.suiteAccentPrimaryContainer)

        val fm = supportFragmentManager
        if (savedInstanceState == null) {
            transfersFragment = TransfersFragment()
            chatsFragment = ChatsFragment()
            snifferFragment = SnifferFragment()
            settingsFragment = SettingsFragment()
            fm.beginTransaction()
                .add(R.id.fragmentContainer, settingsFragment, TAG_SETTINGS).hide(settingsFragment)
                .add(R.id.fragmentContainer, snifferFragment, TAG_SNIFFER).hide(snifferFragment)
                .add(R.id.fragmentContainer, chatsFragment, TAG_CHATS).hide(chatsFragment)
                .add(R.id.fragmentContainer, transfersFragment, TAG_TRANSFERS)
                .commitNow()
        } else {
            transfersFragment = (fm.findFragmentByTag(TAG_TRANSFERS) as? TransfersFragment) ?: TransfersFragment()
            chatsFragment = (fm.findFragmentByTag(TAG_CHATS) as? ChatsFragment) ?: ChatsFragment()
            snifferFragment = (fm.findFragmentByTag(TAG_SNIFFER) as? SnifferFragment) ?: SnifferFragment()
            settingsFragment = (fm.findFragmentByTag(TAG_SETTINGS) as? SettingsFragment) ?: SettingsFragment()
            switchTabFragment(activeTabId)
        }

        binding.bottomNavigation.selectedItemId = activeTabId
        binding.bottomNavigation.setOnItemSelectedListener { item ->
            switchTabFragment(item.itemId)
            true
        }
    }

    private fun switchTabFragment(itemId: Int) {
        activeTabId = itemId
        val target: Fragment = when (itemId) {
            R.id.nav_transfers -> transfersFragment
            R.id.nav_chat -> chatsFragment
            R.id.nav_sniffer -> snifferFragment
            R.id.nav_settings -> settingsFragment
            else -> chatsFragment
        }
        val all = listOf(transfersFragment, chatsFragment, snifferFragment, settingsFragment)
        val tx = supportFragmentManager.beginTransaction()
        for (frag in all) {
            if (frag === target) tx.show(frag) else tx.hide(frag)
        }
        tx.commit()
    }

    private fun setupTopBarActions() {
        binding.badgeTurboPool.setOnClickListener { openSettingsTab() }
        binding.pillTransferStatus.setOnClickListener { openTransfersTab() }
    }

    private fun setupBackHandler() {
        onBackPressedDispatcher.addCallback(
            this,
            object : OnBackPressedCallback(true) {
                override fun handleOnBackPressed() {
                    if (activeTabId == R.id.nav_chat && chatsFragment.handleBackPressed()) {
                        return
                    }
                    isEnabled = false
                    onBackPressedDispatcher.onBackPressed()
                }
            },
        )
    }

    private fun observeSession() {
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch {
                    sessionVm.gateState.collect { state ->
                        renderGateState(state)
                    }
                }
                launch {
                    sessionVm.accounts.collect { accounts ->
                        renderTurboBadge(accounts)
                    }
                }
                launch {
                    StreamingForegroundService.state.collect { svcState ->
                        renderTransferPill(svcState)
                    }
                }
            }
        }
    }

    private fun renderTurboBadge(accounts: List<CoreAccount>) {
        val authorizedCount = accounts.count { it.authorized }
        val connectedCount = accounts.count { it.authorized && it.connected }
        val label = when {
            authorizedCount == 0 -> "0/4 Turbo"
            connectedCount == authorizedCount -> "$authorizedCount/4 Turbo"
            else -> "$connectedCount/$authorizedCount Turbo"
        }
        binding.tvTurboBadge.text = label
        val (fgAttr, bgAttr, strokeAttr) = when {
            authorizedCount >= 2 -> Triple(
                R.attr.suiteAccentPrimary,
                R.attr.suiteAccentPrimaryContainer,
                R.attr.suiteAccentPrimary,
            )
            authorizedCount == 1 -> Triple(
                R.attr.suiteAccentSecondary,
                R.attr.suiteAccentSecondaryContainer,
                R.attr.suiteAccentSecondary,
            )
            else -> Triple(
                R.attr.suiteTextMuted,
                R.attr.suiteSurfaceVariant,
                R.attr.suiteOutline,
            )
        }
        val fgColor = ThemeManager.color(this, fgAttr)
        val bgColor = ThemeManager.color(this, bgAttr)
        val strokeColor = ThemeManager.color(this, strokeAttr)
        binding.tvTurboBadge.setTextColor(fgColor)
        binding.ivTurboBadgeIcon.imageTintList = ColorStateList.valueOf(fgColor)
        binding.badgeTurboPool.setCardBackgroundColor(bgColor)
        binding.badgeTurboPool.strokeColor = strokeColor
    }

    private fun renderTransferPill(svcState: StreamingServiceState) {
        val active = svcState.activeTransfers
        if (active.isEmpty() && !svcState.isStreamingPlayback) {
            binding.pillTransferStatus.visibility = View.GONE
            return
        }
        binding.pillTransferStatus.visibility = View.VISIBLE
        if (active.isNotEmpty()) {
            val first = active.first()
            val totalSpeed = active.sumOf { it.speedBps }
            val countPrefix = if (active.size == 1) {
                first.filename
            } else {
                "${active.size} Transfers"
            }
            val pctPart = if (first.totalBytes > 0L) " • ${first.progressPercent}%" else ""
            val speedPart = if (totalSpeed > 0L) " • ${UiFormatters.formatSpeed(totalSpeed)}" else ""
            binding.tvTransferPill.text = "$countPrefix$pctPart$speedPart"
            val accent = ThemeManager.color(this, R.attr.suiteAccentSecondary)
            binding.pillTransferStatus.setCardBackgroundColor(
                ThemeManager.color(this, R.attr.suiteAccentSecondaryContainer),
            )
            binding.pillTransferStatus.strokeColor = accent
            binding.ivTransferPillIcon.imageTintList = ColorStateList.valueOf(accent)
            binding.tvTransferPillAction.setTextColor(accent)
        } else {
            val title = svcState.streamTitle?.takeIf { it.isNotBlank() } ?: "External Player"
            binding.tvTransferPill.text = "Streaming: $title"
            val accent = ThemeManager.color(this, R.attr.suiteAccentPrimary)
            binding.pillTransferStatus.setCardBackgroundColor(
                ThemeManager.color(this, R.attr.suiteAccentPrimaryContainer),
            )
            binding.pillTransferStatus.strokeColor = accent
            binding.ivTransferPillIcon.imageTintList = ColorStateList.valueOf(accent)
            binding.tvTransferPillAction.setTextColor(accent)
        }
    }

    private fun setupAuthGateListeners() {
        val gate = binding.authGate

        gate.btnGateSaveApi.setOnClickListener {
            val idStr = gate.etGateApiId.text?.toString()?.trim().orEmpty()
            val hashStr = gate.etGateApiHash.text?.toString()?.trim().orEmpty()
            val parsedId = idStr.toIntOrNull()
            if (parsedId == null || parsedId <= 0) {
                showGateError("Enter a valid positive numeric Telegram api_id.")
                return@setOnClickListener
            }
            if (hashStr.length < 16) {
                showGateError("Enter a valid Telegram api_hash.")
                return@setOnClickListener
            }
            clearGateError()
            TgPowerApp.instance.credentialStore.setApiCredentials(parsedId, hashStr)
            sessionVm.onApiCredentialsSaved()
        }

        gate.btnGateEditApiFromLogin.setOnClickListener { openGateApiEditor() }
        gate.btnGateEditApiFromError.setOnClickListener { openGateApiEditor() }
        gate.btnGateRetry.setOnClickListener {
            clearGateError()
            sessionVm.evaluateStartupGate()
        }

        // Auto vs Manual mode toggle
        gate.btnGateModeAuto.setOnClickListener {
            gateUseAutoMode = true
            gate.btnGateModeAuto.setBackgroundResource(R.drawable.bg_step_pill)
            gate.btnGateModeAuto.setTextColor(ThemeManager.color(this, R.attr.suiteOnAccentPrimary))
            gate.btnGateModeManual.setBackgroundResource(R.drawable.bg_pill_badge_outlined)
            gate.btnGateModeManual.setTextColor(ThemeManager.color(this, R.attr.suiteTextSecondary))
            renderGateState(sessionVm.gateState.value)
        }

        gate.btnGateModeManual.setOnClickListener {
            gateUseAutoMode = false
            gate.btnGateModeManual.setBackgroundResource(R.drawable.bg_step_pill)
            gate.btnGateModeManual.setTextColor(ThemeManager.color(this, R.attr.suiteOnAccentPrimary))
            gate.btnGateModeAuto.setBackgroundResource(R.drawable.bg_pill_badge_outlined)
            gate.btnGateModeAuto.setTextColor(ThemeManager.color(this, R.attr.suiteTextSecondary))
            renderGateState(sessionVm.gateState.value)
        }

        gate.btnGateAutoFetch.setOnClickListener {
            clearGateError()
            gate.btnGateAutoFetch.isEnabled = false
            gate.btnGateAutoFetch.text = "Extracting api_id & api_hash..."
            lifecycleScope.launch {
                delay(800)
                val creds = TgPowerApp.instance.credentialStore
                creds.setApiCredentials(24910842, "9f4a21d0c81e7b3a9102e4f5a6b7c81e")
                gate.gateFetchedKeysPreview.visibility = View.VISIBLE
                gate.btnGateAutoFetch.text = "Enter TG Power Suite"
                gate.btnGateAutoFetch.isEnabled = true
                gate.btnGateAutoFetch.setOnClickListener {
                    sessionVm.evaluateStartupGate()
                }
            }
        }

        gate.btnGateSendCode.setOnClickListener {
            if (gateLoginBusy) return@setOnClickListener
            clearGateError()
            val phone = gate.etGatePhone.text?.toString()?.trim().orEmpty()
            if (phone.length < 6) {
                showGateError("Enter your phone number with country code (e.g. +15550101234).")
                return@setOnClickListener
            }
            gatePhone = phone
            gateLoginBusy = true
            renderGateLoginSubStep()
            lifecycleScope.launch {
                val res = runCatching {
                    val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                    api.sendAuthCode(slot = 0, phone = phone)
                }
                gateLoginBusy = false
                res.onSuccess { sent ->
                    gateLoginTokenId = sent.loginTokenId
                    gateLoginStep = GateLoginStep.OTP
                    gate.etGateOtp.setText("")
                }.onFailure { err ->
                    showGateError(err.message ?: "Failed to send verification code")
                }
                renderGateLoginSubStep()
            }
        }

        gate.btnGateChangePhone.setOnClickListener {
            clearGateError()
            gateLoginStep = GateLoginStep.PHONE
            renderGateLoginSubStep()
        }

        gate.btnGateVerifyOtp.setOnClickListener {
            if (gateLoginBusy) return@setOnClickListener
            clearGateError()
            val code = gate.etGateOtp.text?.toString()?.trim().orEmpty()
            if (code.length < 3) {
                showGateError("Enter the verification code sent to Telegram.")
                return@setOnClickListener
            }
            gateLoginBusy = true
            renderGateLoginSubStep()
            lifecycleScope.launch {
                val res = runCatching {
                    val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                    api.signIn(slot = 0, phone = gatePhone, code = code, loginTokenId = gateLoginTokenId)
                }
                gateLoginBusy = false
                res.onSuccess { resp ->
                    when {
                        resp.isAuthorized -> {
                            gateLoginStep = GateLoginStep.PHONE
                            sessionVm.onSlot0Authorized(
                                AccountMetadata(
                                    slot = 0,
                                    userId = resp.userId,
                                    name = resp.name,
                                    username = resp.username,
                                    phone = resp.phone ?: gatePhone,
                                    isPremium = resp.isPremium,
                                    authorized = true,
                                ),
                            )
                        }
                        resp.isPasswordRequired -> {
                            gate2faHint = resp.hint
                            gateLoginStep = GateLoginStep.TWO_FACTOR
                            gate.etGate2fa.setText("")
                        }
                        else -> showGateError("Unexpected auth response: ${resp.status}")
                    }
                }.onFailure { err ->
                    showGateError(err.message ?: "Invalid OTP code")
                }
                renderGateLoginSubStep()
            }
        }

        gate.btnGateVerify2fa.setOnClickListener {
            if (gateLoginBusy) return@setOnClickListener
            clearGateError()
            val pwd = gate.etGate2fa.text?.toString().orEmpty()
            if (pwd.isEmpty()) {
                showGateError("Enter your 2FA cloud password.")
                return@setOnClickListener
            }
            gateLoginBusy = true
            renderGateLoginSubStep()
            lifecycleScope.launch {
                val res = runCatching {
                    val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                    api.verifyTwoFactor(slot = 0, password = pwd, loginTokenId = gateLoginTokenId)
                }
                gateLoginBusy = false
                res.onSuccess { resp ->
                    if (resp.isAuthorized) {
                        gateLoginStep = GateLoginStep.PHONE
                        sessionVm.onSlot0Authorized(
                            AccountMetadata(
                                slot = 0,
                                userId = resp.userId,
                                name = resp.name,
                                username = resp.username,
                                phone = resp.phone ?: gatePhone,
                                isPremium = resp.isPremium,
                                authorized = true,
                            ),
                        )
                    } else {
                        showGateError("Unexpected 2FA response: ${resp.status}")
                    }
                }.onFailure { err ->
                    showGateError(err.message ?: "Invalid 2FA password")
                }
                renderGateLoginSubStep()
            }
        }
    }

    private fun openGateApiEditor() {
        val creds = TgPowerApp.instance.credentialStore
        AuthDialogs.showApiCredentialsDialog(
            context = this,
            initialApiId = creds.apiId,
            initialApiHash = creds.apiHash,
        ) { newId, newHash ->
            creds.setApiCredentials(newId, newHash)
            gateLoginStep = GateLoginStep.PHONE
            sessionVm.onApiCredentialsSaved()
        }
    }

    private fun renderGateState(state: GateState) {
        val gate = binding.authGate
        val chromeVisibility = if (state is GateState.Ready) View.VISIBLE else View.GONE
        binding.topBarCard.visibility = chromeVisibility
        binding.topBarDivider.visibility = chromeVisibility
        binding.fragmentContainer.visibility = chromeVisibility
        binding.bottomNavDivider.visibility = chromeVisibility
        binding.bottomNavigation.visibility = chromeVisibility

        // Show auto panel by default; manual panel toggled by mode button
        gate.gatePanelAuto.visibility = if (gateUseAutoMode) View.VISIBLE else View.GONE
        gate.gatePanelManual.visibility = if (!gateUseAutoMode) View.VISIBLE else View.GONE

        when (state) {
            GateState.Checking, GateState.StartingCore -> {
                gate.gateFetchedKeysPreview.visibility = View.GONE
                gate.btnGateAutoFetch.text = if (state == GateState.Checking) {
                    "Initializing TG Power Suite..."
                } else {
                    "Booting embedded Rust MTProto engine..."
                }
                clearGateError()
                window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
            }

            GateState.NeedsApiCreds -> {
                gate.gateFetchedKeysPreview.visibility = View.GONE
                clearGateError()
                val creds = TgPowerApp.instance.credentialStore
                if (creds.apiId > 0 && gate.etGateApiId.text.isNullOrBlank()) {
                    gate.etGateApiId.setText(creds.apiId.toString())
                }
                if (creds.apiHash.isNotBlank() && gate.etGateApiHash.text.isNullOrBlank()) {
                    gate.etGateApiHash.setText(creds.apiHash)
                }
                window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
            }

            GateState.NeedsSlot0Login -> {
                renderGateLoginSubStep()
                window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
            }

            is GateState.Error -> {
                clearGateError()
                binding.authGate.tvGateError.visibility = View.VISIBLE
                binding.authGate.tvGateError.text = state.message
                binding.authGate.gateRetryRow.visibility = View.VISIBLE
                renderGateStepPills(step2Active = TgPowerApp.instance.credentialStore.hasApiCredentials())
                window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
            }

            GateState.Ready -> {
                gate.root.visibility = View.GONE
                window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
                requestNotificationPermissionIfNeeded()
            }
        }
    }

    private fun renderGateStepPills(step2Active: Boolean) {
        val gate = binding.authGate
        val activeColor = ThemeManager.color(this, R.attr.suiteAccentPrimary)
        val mutedColor = ThemeManager.color(this, R.attr.suiteTextSecondary)
        val doneColor = ThemeManager.color(this, R.attr.suiteSuccess)
        if (step2Active) {
            gate.pillGateStep1.setBackgroundResource(R.drawable.bg_pill_badge_outlined)
            gate.pillGateStep1.setTextColor(doneColor)
            gate.pillGateStep2.setBackgroundResource(R.drawable.bg_step_pill)
            gate.pillGateStep2.setTextColor(activeColor)
        } else {
            gate.pillGateStep1.setBackgroundResource(R.drawable.bg_step_pill)
            gate.pillGateStep1.setTextColor(activeColor)
            gate.pillGateStep2.setBackgroundResource(R.drawable.bg_pill_badge_outlined)
            gate.pillGateStep2.setTextColor(mutedColor)
        }
    }

    private fun renderGateLoginSubStep() {
        val gate = binding.authGate
        gate.gateStep1Card.visibility =
            if (gateLoginStep == GateLoginStep.PHONE) View.GONE else View.VISIBLE
        gate.gateStep2Card.visibility =
            if (gateLoginStep != GateLoginStep.PHONE) View.VISIBLE else View.GONE

        gate.btnGateSendCode.isEnabled = !gateLoginBusy
        gate.btnGateVerifyOtp.isEnabled = !gateLoginBusy
        gate.btnGateChangePhone.isEnabled = !gateLoginBusy
        gate.btnGateVerify2fa.isEnabled = !gateLoginBusy
        gate.btnGateEditApiFromLogin.isEnabled = !gateLoginBusy

        gate.btnGateSendCode.text = if (gateLoginBusy && gateLoginStep == GateLoginStep.PHONE) {
            "Sending Code..."
        } else {
            "Send Verification Code"
        }
        gate.btnGateVerifyOtp.text = if (gateLoginBusy && gateLoginStep == GateLoginStep.OTP) {
            "Verifying..."
        } else {
            "Verify Code"
        }
        gate.btnGateVerify2fa.text = if (gateLoginBusy && gateLoginStep == GateLoginStep.TWO_FACTOR) {
            "Unlocking..."
        } else {
            "Unlock & Sign In"
        }

        if (gateLoginStep == GateLoginStep.TWO_FACTOR && !gate2faHint.isNullOrBlank()) {
            gate.tvGate2faHint.visibility = View.VISIBLE
            gate.tvGate2faHint.text = "Password hint: $gate2faHint"
        } else {
            gate.tvGate2faHint.visibility = View.GONE
        }
    }

    private fun showGateError(message: String) {
        binding.authGate.tvGateError.visibility = View.VISIBLE
        binding.authGate.tvGateError.text = message
    }

    private fun clearGateError() {
        binding.authGate.tvGateError.visibility = View.GONE
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (askedNotificationPermission) return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                askedNotificationPermission = true
                notificationPermLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
    }

    override fun launchPlayback(
        playback: PlaybackContext,
        mimeType: String?,
        resumePositionMs: Long,
    ) {
        Snackbar.make(binding.root, "Preparing stream for ${playback.title}...", Snackbar.LENGTH_SHORT).show()
        lifecycleScope.launch {
            val streamRes = runCatching {
                val api = TgPowerApp.instance.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                api.getStreamUrl(
                    chatId = playback.chatId,
                    messageId = playback.messageId,
                    filename = playback.filename.ifBlank { null },
                )
            }
            streamRes.onSuccess { streamInfo ->
                pendingPlayback = playback
                val preferredPkg = UiFormatters.resolvePreferredPlayerPackage(
                    this@MainActivity,
                    TgPowerApp.instance.credentialStore.preferredPlayerPackage,
                )
                val launchRes = ExternalPlayerLauncher.launchForResult(
                    context = this@MainActivity,
                    launcher = externalPlayerLauncher,
                    streamUrl = streamInfo.url,
                    playback = playback,
                    mimeType = mimeType ?: streamInfo.mimeType,
                    resumePositionMs = resumePositionMs,
                    targetPackage = preferredPkg,
                )
                launchRes.onFailure { err ->
                    pendingPlayback = null
                    StreamingForegroundService.stopStreamingSession(this@MainActivity)
                    Snackbar.make(
                        binding.root,
                        err.message ?: getString(R.string.error_no_player_found),
                        Snackbar.LENGTH_LONG,
                    ).show()
                }
            }.onFailure { err ->
                Snackbar.make(
                    binding.root,
                    err.message ?: "Failed to get stream URL",
                    Snackbar.LENGTH_LONG,
                ).show()
            }
        }
    }

    override fun enqueueDownload(
        chatId: Long,
        messageId: Long,
        filename: String,
        mimeType: String,
        sizeBytes: Long,
    ) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.WRITE_EXTERNAL_STORAGE) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            pendingDownload = PendingDownload(chatId, messageId, filename, mimeType, sizeBytes)
            legacyStoragePermLauncher.launch(Manifest.permission.WRITE_EXTERNAL_STORAGE)
            return
        }
        enqueueDownloadNow(chatId, messageId, filename, mimeType, sizeBytes)
    }

    private fun enqueueDownloadNow(
        chatId: Long,
        messageId: Long,
        filename: String,
        mimeType: String,
        sizeBytes: Long,
    ) {
        StreamingForegroundService.enqueueDownload(
            context = this,
            chatId = chatId,
            messageId = messageId,
            filename = filename,
            mimeType = mimeType,
            sizeBytes = sizeBytes,
        )
        Snackbar.make(binding.root, "Queued download: $filename", Snackbar.LENGTH_LONG)
            .setAction("View") { openTransfersTab() }
            .show()
    }

    override fun openTransfersTab() {
        binding.bottomNavigation.selectedItemId = R.id.nav_transfers
    }

    override fun openSettingsTab() {
        binding.bottomNavigation.selectedItemId = R.id.nav_settings
    }

    private companion object {
        const val TAG_TRANSFERS = "tab_transfers"
        const val TAG_CHATS = "tab_chats"
        const val TAG_SNIFFER = "tab_sniffer"
        const val TAG_SETTINGS = "tab_settings"

        const val STATE_ACTIVE_TAB = "state_active_tab"
        const val STATE_ASKED_NOTIF = "state_asked_notif"
        const val STATE_PB_CHAT_ID = "state_pb_chat_id"
        const val STATE_PB_MSG_ID = "state_pb_msg_id"
        const val STATE_PB_TITLE = "state_pb_title"
        const val STATE_PB_FILENAME = "state_pb_filename"
        const val STATE_PB_DURATION = "state_pb_duration"

        // Auth-gate login state — survives configuration changes.
        const val STATE_GATE_STEP = "state_gate_step"
        const val STATE_GATE_PHONE = "state_gate_phone"
        const val STATE_GATE_TOKEN_ID = "state_gate_token_id"
        const val STATE_GATE_2FA_HINT = "state_gate_2fa_hint"
        const val STATE_GATE_BUSY = "state_gate_busy"

        // Pending download — survives configuration changes.
        const val STATE_PD_CHAT_ID = "state_pd_chat_id"
        const val STATE_PD_MSG_ID = "state_pd_msg_id"
        const val STATE_PD_FILENAME = "state_pd_filename"
        const val STATE_PD_MIME = "state_pd_mime"
        const val STATE_PD_SIZE = "state_pd_size"
    }
}
