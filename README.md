# TeleVortex

**TeleVortex** is a fast, local-first, zero-configuration Telegram media streaming, turbo upload, and cinema suite powered by a **Rust MTProto streaming core** (`tg-rust-core`), a **Python FastAPI/Telethon backend**, a **React + Vite web/desktop UI**, and a **native Android client**.

![TeleVortex Cinema View](docs/screenshots/cinema-desktop.png)

## Key Features

- **Rust-First Streaming Core (`tg-rust-core`)**: High-throughput MTProto range streaming via `grammers` + `axum` with adaptive multi-account scheduling, session-aware seek cancellation, bounded memory caching, and RFC 9110 `206 Partial Content` / `416` compliance.
- **Responsive VLC Integration & Authoritative Resume**:
  - Instant non-blocking VLC controls (pause, resume, seek, volume, fullscreen, stop) even during cold-cache buffering.
  - Authoritative playback progress synced directly from VLC's localhost Lua HTTP telemetry — never guessed from byte-range offsets — with Continue Watching persistence and exact timestamp resume on reopen.
- **Zero-Configuration Local Security**:
  - Binds to `127.0.0.1:8088` and `127.0.0.1:8099` by default with no app-level account registration, sign-in walls, or manual API tokens.
  - Automatically generates installation-scoped `0600` secrets (`.app_auth_token`, `.rust_core_token`) and `HttpOnly; SameSite=Lax` loopback cookies.
  - Optional LAN device pairing via short-lived 6-digit codes in Settings.
  - No subscriptions, telemetry, ads, or artificial speed/feature locks.
- **Telegram Cinema, Uploader & Sniffer**: Browse channels and Saved Messages, stream with subtitles and multi-stage thumbnails, queue multi-account turbo uploads, and recover automatically from transient MTProto drops (`ACRM`).
- **Cross-Platform**: Linux (`.AppImage`, `.deb`, `PKGBUILD`, portable `.tar.gz`, systemd user unit), Windows (`.exe` installer & portable `.zip`), macOS (`.dmg`/`.app` for Intel / Rosetta 2 + native Apple Silicon build script), Android (`.apk`), and multi-arch Docker (`linux/amd64`, `linux/arm64`).

## Quick Start

### Option A: Prebuilt Downloads or Docker

Download the latest release package from [GitHub Releases](https://github.com/Myselfnandha/TeleVortex/releases/latest), or run via Docker:

```bash
docker run -d --name televortex \
  -p 127.0.0.1:8088:8088 \
  -v televortex_data:/app/backend/data \
  -v televortex_sessions:/app/backend/sessions \
  -v televortex_downloads:/app/backend/downloads \
  ghcr.io/myselfnandha/televortex:latest
```

### Option B: Build from Source

```bash
git clone https://github.com/Myselfnandha/TeleVortex.git
cd TeleVortex
cp .env.example .env
# Edit .env and set TG_API_ID and TG_API_HASH from https://my.telegram.org

# 1. Build Rust streaming core
cd rust_core && cargo build --release && cd ..

# 2. Build frontend UI
cd frontend-reui && npm ci && npm run build && cd ..

# 3. Install Python backend dependencies & launch
python3 -m venv venv
source venv/bin/activate
pip install -r backend/requirements.txt
cd backend && python run.py
```

Open `http://127.0.0.1:8088` and sign in to your Telegram account via QR code or phone + OTP/2FA.

## Documentation

- [Installation Guide](INSTALLATION.md)
- [Architecture Overview](ARCHITECTURE.md)
- [Security Model](SECURITY.md)
- [Troubleshooting](TROUBLESHOOTING.md)
- [Contributing](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)
- [Third-Party Notices](THIRD_PARTY_NOTICES.md)

## License

Released under the [MIT License](LICENSE).
