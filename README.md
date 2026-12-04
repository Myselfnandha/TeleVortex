# TeleVortex

**TeleVortex** is a fast, local-first, single-user Telegram media streaming, turbo upload, and cloud cinema desktop & mobile suite powered by a **Rust MTProto streaming core** (`tg-rust-core`), a **Python FastAPI/Telethon backend**, a **React + Vite web/desktop UI**, and a **native Android client**.

## Key Features

- **Rust-First Streaming Core (`tg-rust-core`)**: High-throughput MTProto range streaming via `grammers` + `axum` with adaptive multi-account scheduling, seek-generation isolation, bounded memory cache, and HTTP `206 Partial Content` / `416` compliance for instant VLC and browser seeking.
- **Zero-Configuration Local Security**:
  - Binds to loopback (`127.0.0.1:8088` and `127.0.0.1:8099`) by default.
  - Automatically generates installation-scoped secrets (`.app_auth_token` and `.rust_core_token`, `0600` permissions) on first launch — no manual `API_AUTH_TOKEN` setup or app-level sign-up/login required.
  - Direct loopback browser sessions receive an `HttpOnly; SameSite=Lax` cookie automatically.
  - External players (VLC, mobile players, QR links) use short-lived, scoped, revocable playback grants.
  - Optional LAN access uses one-time 6-digit pairing codes generated in Settings.
- **Telegram Cinema & Subtitle Suite**: Browse channels, Saved Messages, and media feeds; launch VLC with instant seek/resume or play directly in the web player with multi-stage thumbnail and subtitle support.
- **Turbo Multi-Account Uploader & Sniffer**: Parallel chunked uploads, channel media sniffer, and automatic connection recovery (`ACRM`).
- **Cross-Platform**: Linux (AppImage / `.deb` / systemd), macOS (`.app` / `.dmg` for Apple Silicon & Intel), Windows, Android (`.apk`), and Docker.

## Quick Start

1. **Configure Telegram API credentials**:
   ```bash
   cp .env.example .env
   # Edit .env and set TG_API_ID and TG_API_HASH from https://my.telegram.org
   ```
2. **Build & Run**:
   ```bash
   # Build Rust core
   cd rust_core && cargo build --release && cd ..

   # Build Frontend
   cd frontend-reui && npm ci && npm run build && cd ..

   # Start Backend
   python3 -m venv venv
   source venv/bin/activate
   pip install -r backend/requirements.txt
   cd backend && python run.py
   ```
3. Open `http://127.0.0.1:8088` in your browser and connect your Telegram account via QR code or phone + OTP/2FA.

## Documentation

- [Installation Guide](INSTALLATION.md)
- [Architecture Overview](ARCHITECTURE.md)
- [Security Model](SECURITY.md)
- [Troubleshooting](TROUBLESHOOTING.md)
- [Contributing](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)

## License

Released under the [MIT License](LICENSE).
