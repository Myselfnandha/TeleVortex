# Installation Guide

## Prerequisites

- **Telegram API Credentials**: Obtain `API_ID` and `API_HASH` from [my.telegram.org](https://my.telegram.org).
- **VLC Media Player** (optional, recommended for native desktop playback).
- **FFmpeg** (optional, for subtitle extraction and thumbnail generation).

## Option 1: Prebuilt Releases (Recommended)

Download the latest release artifact for your platform from **GitHub Releases**:

- **Linux**: `.AppImage` or `.deb` package
- **macOS**: `.dmg` / `.app` bundle (`arm64` Apple Silicon & `x86_64` Intel)
  > **Note on macOS Gatekeeper**: Release `.app`/`.dmg` builds are currently unsigned. On first launch, right-click the app -> **Open**, or run `xattr -dr com.apple.quarantine /Applications/TeleVortex.app`.
- **Windows**: Windows package archive
- **Android**: `app-release.apk` (or debug APK from CI artifacts)

## Option 2: Build from Source

### 1. Clone & Configure
```bash
git clone https://github.com/Myselfnandha/TeleVortex.git
cd TeleVortex
cp .env.example .env
# Add your TG_API_ID and TG_API_HASH to .env
```

### 2. Build Components
```bash
# Rust streaming core
cd rust_core && cargo build --release && cd ..

# Frontend UI
cd frontend-reui && npm ci && npm run build && cd ..

# Python backend
python3 -m venv venv
source venv/bin/activate
pip install -r backend/requirements.txt
```

### 3. Launch
```bash
cd backend
python run.py
```
Open `http://127.0.0.1:8088` and connect your Telegram account via QR code or phone number.

## Enabling LAN Access (Optional)

By default, TeleVortex binds to `127.0.0.1`. To access it from a phone or tablet on your local network:
1. Set `HOST=0.0.0.0` in `.env` and restart TeleVortex.
2. Open **Settings -> LAN Device Pairing** on your host computer and click **Generate LAN Pairing Code**.
3. Open `http://<host-lan-ip>:8088` on your mobile device and enter the 6-digit code.
