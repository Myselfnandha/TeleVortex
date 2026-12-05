package com.tgpowersuite.app.ui

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.text.TextUtils
import android.view.LayoutInflater
import android.view.View
import androidx.core.widget.doAfterTextChanged
import androidx.recyclerview.widget.LinearLayoutManager
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.tgpowersuite.app.R
import com.tgpowersuite.app.TgPowerApp
import com.tgpowersuite.app.core.CoreDialog
import com.tgpowersuite.app.data.AccountMetadata
import com.tgpowersuite.app.databinding.DialogApiCredentialsBinding
import com.tgpowersuite.app.databinding.DialogChatPickerBinding
import com.tgpowersuite.app.databinding.DialogSlotLoginBinding
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

object AuthDialogs {

    private enum class LoginStep {
        PHONE,
        OTP,
        TWO_FACTOR,
    }

    fun showApiCredentialsDialog(
        context: Context,
        initialApiId: Int,
        initialApiHash: String,
        onSaved: (Int, String) -> Unit,
    ) {
        val binding = DialogApiCredentialsBinding.inflate(LayoutInflater.from(context))
        if (initialApiId > 0) {
            binding.etDialogApiId.setText(initialApiId.toString())
        }
        if (initialApiHash.isNotBlank()) {
            binding.etDialogApiHash.setText(initialApiHash)
        }

        // Inline validation: clear error as user types
        binding.etDialogApiId.doAfterTextChanged {
            binding.tvDialogApiError.visibility = View.GONE
        }
        binding.etDialogApiHash.doAfterTextChanged {
            binding.tvDialogApiError.visibility = View.GONE
        }

        val dialog = MaterialAlertDialogBuilder(context, R.style.ThemeOverlay_TGPowerSuite_AlertDialog)
            .setTitle("Telegram API Credentials")
            .setView(binding.root)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Save", null)
            .create()

        dialog.setOnShowListener {
            val positive = dialog.getButton(android.app.AlertDialog.BUTTON_POSITIVE)
            positive.setOnClickListener {
                val idText = binding.etDialogApiId.text?.toString()?.trim().orEmpty()
                val hashText = binding.etDialogApiHash.text?.toString()?.trim().orEmpty()
                val parsedId = idText.toIntOrNull()
                if (parsedId == null || parsedId <= 0) {
                    binding.tvDialogApiError.visibility = View.VISIBLE
                    binding.tvDialogApiError.text = "Please enter a valid positive numeric api_id."
                    return@setOnClickListener
                }
                if (hashText.length < 16) {
                    binding.tvDialogApiError.visibility = View.VISIBLE
                    binding.tvDialogApiError.text = "Please enter a valid Telegram api_hash."
                    return@setOnClickListener
                }
                binding.tvDialogApiError.visibility = View.GONE
                onSaved(parsedId, hashText)
                dialog.dismiss()
            }

            // Make my.telegram.org link clickable
            binding.root.findViewById<android.widget.TextView>(R.id.tvDialogApiDesc)?.let { desc ->
                desc.movementMethod = android.text.method.LinkMovementMethod.getInstance()
            }
        }
        dialog.show()
    }

    fun showSlotLoginDialog(
        context: Context,
        scope: CoroutineScope,
        slot: Int,
        onAuthorized: (AccountMetadata) -> Unit,
    ) {
        val binding = DialogSlotLoginBinding.inflate(LayoutInflater.from(context))
        val slotLabel = if (slot == 0) "Primary Account (Slot 0)" else "Turbo Secondary (Slot $slot)"

        val dialog = MaterialAlertDialogBuilder(context, R.style.ThemeOverlay_TGPowerSuite_AlertDialog)
            .setTitle("Sign In · $slotLabel")
            .setView(binding.root)
            .setCancelable(true)
            .create()

        var step = LoginStep.PHONE
        var activeCountryCode = "+1"
        var activePhone = ""
        var loginTokenId = ""
        var hint: String? = null
        var inFlight = false

        fun renderStep() {
            binding.dialogPhoneGroup.visibility = if (step == LoginStep.PHONE) View.VISIBLE else View.GONE
            binding.dialogOtpGroup.visibility = if (step == LoginStep.OTP) View.VISIBLE else View.GONE
            binding.dialog2faGroup.visibility = if (step == LoginStep.TWO_FACTOR) View.VISIBLE else View.GONE
            binding.btnDialogLoginBack.visibility = if (step == LoginStep.OTP) View.VISIBLE else View.GONE
            binding.dialogLoginProgress.visibility = if (inFlight) View.VISIBLE else View.GONE
            binding.btnDialogLoginAction.isEnabled = !inFlight
            binding.btnDialogLoginCancel.isEnabled = !inFlight
            binding.btnDialogLoginBack.isEnabled = !inFlight

            when (step) {
                LoginStep.PHONE -> {
                    binding.tvDialogSlotSubtitle.text = "Enter phone number with country code (e.g. +15550101234)."
                    binding.btnDialogLoginAction.text = "Send Code"
                }
                LoginStep.OTP -> {
                    binding.tvDialogSlotSubtitle.text = "Enter the verification code sent to $activePhone."
                    binding.btnDialogLoginAction.text = "Sign In"
                }
                LoginStep.TWO_FACTOR -> {
                    binding.tvDialogSlotSubtitle.text = "This account has Two-Step Verification enabled."
                    if (!hint.isNullOrBlank()) {
                        binding.tvDialog2faHint.visibility = View.VISIBLE
                        binding.tvDialog2faHint.text = "Password hint: $hint"
                    } else {
                        binding.tvDialog2faHint.visibility = View.GONE
                    }
                    binding.btnDialogLoginAction.text = "Verify 2FA"
                }
            }
        }

        fun showError(message: String) {
            binding.tvDialogLoginError.visibility = View.VISIBLE
            binding.tvDialogLoginError.text = message
        }

        fun clearError() {
            binding.tvDialogLoginError.visibility = View.GONE
        }

        renderStep()

        // Country code picker
        binding.btnDialogCountryCode.setOnClickListener {
            val codes = listOf("+1", "+44", "+61", "+81", "+65", "+91", "+971", "+52", "+55", "+7")
            val selectedCode = activeCountryCode
            val selectedIndex = codes.indexOf(selectedCode).coerceAtLeast(0)
            MaterialAlertDialogBuilder(context, R.style.ThemeOverlay_TGPowerSuite_AlertDialog)
                .setTitle("Country Code")
                .setSingleChoiceItems(codes.toTypedArray(), selectedIndex) { _, which ->
                    activeCountryCode = codes[which]
                    binding.btnDialogCountryCode.text = activeCountryCode
                }
                .setPositiveButton("OK", null)
                .setNegativeButton("Cancel", null)
                .show()
        }

        binding.btnDialogLoginCancel.setOnClickListener { dialog.dismiss() }
        binding.btnDialogLoginBack.setOnClickListener {
            clearError()
            step = LoginStep.PHONE
            renderStep()
        }

        binding.btnDialogLoginAction.setOnClickListener {
            if (inFlight) return@setOnClickListener
            clearError()
            val app = TgPowerApp.instance

            when (step) {
                LoginStep.PHONE -> {
                    val phoneDigits = binding.etDialogPhone.text?.toString()?.trim().orEmpty()
                    if (phoneDigits.length < 6) {
                        showError("Enter a valid phone number including country code.")
                        return@setOnClickListener
                    }
                    activePhone = activeCountryCode + phoneDigits
                    inFlight = true
                    renderStep()
                    scope.launch {
                        val res = runCatching {
                            val api = app.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                            api.sendAuthCode(slot, activePhone)
                        }
                        inFlight = false
                        res.onSuccess { sent ->
                            loginTokenId = sent.loginTokenId
                            step = LoginStep.OTP
                            binding.etDialogOtp.setText("")
                        }.onFailure { err ->
                            showError(err.message ?: "Failed to send OTP code")
                        }
                        renderStep()
                    }
                }

                LoginStep.OTP -> {
                    val code = binding.etDialogOtp.text?.toString()?.trim().orEmpty()
                    if (code.length < 3) {
                        showError("Enter the OTP code from Telegram.")
                        return@setOnClickListener
                    }
                    inFlight = true
                    renderStep()
                    scope.launch {
                        val res = runCatching {
                            val api = app.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                            api.signIn(slot, activePhone, code, loginTokenId)
                        }
                        inFlight = false
                        res.onSuccess { resp ->
                            when {
                                resp.isAuthorized -> {
                                    val meta = AccountMetadata(
                                        slot = slot,
                                        userId = resp.userId,
                                        name = resp.name,
                                        username = resp.username,
                                        phone = resp.phone ?: activePhone,
                                        isPremium = resp.isPremium,
                                        authorized = true,
                                    )
                                    app.credentialStore.saveAccountMetadata(meta)
                                    onAuthorized(meta)
                                    dialog.dismiss()
                                }
                                resp.isPasswordRequired -> {
                                    hint = resp.hint
                                    step = LoginStep.TWO_FACTOR
                                    binding.etDialog2fa.setText("")
                                    renderStep()
                                }
                                else -> {
                                    showError("Unexpected sign-in state: ${resp.status}")
                                    renderStep()
                                }
                            }
                        }.onFailure { err ->
                            showError(err.message ?: "OTP verification failed")
                            renderStep()
                        }
                    }
                }

                LoginStep.TWO_FACTOR -> {
                    val password = binding.etDialog2fa.text?.toString().orEmpty()
                    if (password.isEmpty()) {
                        showError("Enter your 2FA cloud password.")
                        return@setOnClickListener
                    }
                    inFlight = true
                    renderStep()
                    scope.launch {
                        val res = runCatching {
                            val api = app.ensureCoreReady(restoreSavedSlots = false).getOrThrow()
                            api.verifyTwoFactor(slot, password, loginTokenId)
                        }
                        inFlight = false
                        res.onSuccess { resp ->
                            if (resp.isAuthorized) {
                                val meta = AccountMetadata(
                                    slot = slot,
                                    userId = resp.userId,
                                    name = resp.name,
                                    username = resp.username,
                                    phone = resp.phone ?: activePhone,
                                    isPremium = resp.isPremium,
                                    authorized = true,
                                )
                                app.credentialStore.saveAccountMetadata(meta)
                                onAuthorized(meta)
                                dialog.dismiss()
                            } else {
                                showError("Unexpected 2FA response: ${resp.status}")
                                renderStep()
                            }
                        }.onFailure { err ->
                            showError(err.message ?: "2FA verification failed")
                            renderStep()
                        }
                    }
                }
            }
        }

        dialog.show()
    }

    fun showChatPickerDialog(
        context: Context,
        dialogs: List<CoreDialog>,
        title: String = "Select Chat or Channel",
        onSelected: (CoreDialog) -> Unit,
    ) {
        val binding = DialogChatPickerBinding.inflate(LayoutInflater.from(context))
        var dialogRef: androidx.appcompat.app.AlertDialog? = null

        val adapter = DialogAdapter { chosen ->
            onSelected(chosen)
            dialogRef?.dismiss()
        }

        binding.rvChatPicker.layoutManager = LinearLayoutManager(context)
        binding.rvChatPicker.adapter = adapter

        fun applyFilter(rawQuery: String) {
            val q = rawQuery.trim()
            val filtered = if (q.isEmpty()) {
                dialogs
            } else {
                dialogs.filter {
                    it.title.contains(q, ignoreCase = true) ||
                        (it.username?.contains(q, ignoreCase = true) == true)
                }
            }
            adapter.submitList(filtered)
            binding.tvChatPickerEmpty.visibility = if (filtered.isEmpty()) View.VISIBLE else View.GONE
        }

        applyFilter("")
        binding.etChatPickerSearch.doAfterTextChanged { editable ->
            applyFilter(editable?.toString().orEmpty())
        }

        dialogRef = MaterialAlertDialogBuilder(context, R.style.ThemeOverlay_TGPowerSuite_AlertDialog)
            .setTitle(title)
            .setView(binding.root)
            .setNegativeButton("Close", null)
            .show()
    }
}
