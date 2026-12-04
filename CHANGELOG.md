# Changelog

All notable changes to **TeleVortex** are documented in this file.

## [1.0.0] - 2026-12-04

### Added
- **TeleVortex Public Release**: Rebranded and packaged the single-user, local-first Telegram media streaming and turbo upload suite.
- **Zero-Configuration Local Security**:
  - Automatic installation-scoped `.app_auth_token` and `.rust_core_token` generation (`0600` file permissions).
  - Automatic `HttpOnly; SameSite=Lax` cookie issuance for direct loopback browser requests.
  - One-time 6-digit LAN device pairing (`POST /api/auth/lan/pair-code` & `POST /api/auth/lan/pair`) for opt-in LAN access.
- **First-Launch Telegram Onboarding**: Direct dashboard launch when a Telegram session exists; automatic Telegram QR/Phone/2FA connection modal on first run without application-level sign-up or login walls.
- **Cross-Platform Packaging & CI/CD**:
  - GitHub Actions CI (`ci.yml`), Android APK workflow (`android-apk.yml`), and multi-platform release workflow (`release.yml`) for Linux (`AppImage`, `.deb`), macOS (`arm64`, `x86_64`), Windows, and Android.

### Preserved
- Rust-first streaming core (`tg-rust-core`) with `grammers` 0.11.0, bounded cache, seek-generation isolation, and ACRM connection recovery.
- Scoped, expiring, and durably revocable playback grants for VLC and QR playback.
- Existing Telegram sessions, SQLite history, and turbo account slots.
