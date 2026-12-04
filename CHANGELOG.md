# Changelog

All notable changes to **TeleVortex** are documented in this file.

## [1.1.0] - 2026-12-04

### Fixed
- **VLC Control Responsiveness & Session Cancellation**:
  - Added per-session seek-generation cancellation in `tg-rust-core` (`POST /api/stream/cancel` and `tokio::select!` request fencing) and `rust_bridge.py` so obsolete chunk requests drop immediately on seek/disconnect without monopolizing semaphores or account connections.
  - Cancelled superseded Chunk 0 and lookahead wire tasks on seek (including backward seeks to offset `0`) while preserving useful RAM buffer segments for pause/resume and independent playback sessions.
- **Authoritative VLC Playback Progress & Resume Synchronization**:
  - Synchronized Continue Watching and resume timestamps exclusively from VLC's localhost Lua HTTP telemetry (`time`, `length`, `state`) rather than HTTP Range offsets or prefetched bytes.
  - Restored saved resume timestamps after VLC initializes media (`length > 0`), preserved last confirmed positions across buffering and transient telemetry errors, supported backward seeks below `10s`, protected against stale session updates, and ensured persistence on pause, seek completion, stop, and exit.
- **Cross-Platform Packaging & Frozen Config Persistence**:
  - Added automatic VLC binary discovery for Linux, Windows, and macOS standard install paths.
  - Persisted `.env` configuration to the writable OS user-data directory when running from frozen/packaged builds.

### Added
- Multi-architecture Linux (`x86_64`, `arm64`) `.deb`, `.AppImage`, portable `.tar.gz`, systemd user unit, and Arch Linux `PKGBUILD`.
- Windows `x86_64` Inno Setup installer and portable `.zip`, macOS `x86_64` `.app`/`.dmg` (Apple Silicon script included; native CI ARM64 DMG omitted when GitHub ARM64 macOS runners are unavailable), Android `arm64-v8a` APK, and multi-arch GHCR Docker images (`linux/amd64`, `linux/arm64`).

## [1.0.0] - 2026-12-04

### Added
- Initial public release of TeleVortex with Rust MTProto streaming core, zero-configuration local security, LAN 6-digit pairing, and Cinema/Uploader/Sniffer UI.
