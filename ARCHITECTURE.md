# TeleVortex Architecture

TeleVortex combines a Rust MTProto streaming engine, a Python FastAPI control plane, a React/Vite UI, and an optional Android native client.

```
┌─────────────────────────┐      HTTP / WebSocket       ┌──────────────────────────────┐
│  React + Vite UI        │ ◄─────────────────────────► │  Python FastAPI Backend      │
│  (frontend-reui)        │   HttpOnly Cookie + CSRF    │  (backend/app)               │
└─────────────────────────┘                             │  - Telethon Auth & Metadata  │
                                                        │  - Playback Grants & History │
┌─────────────────────────┐   HTTP Range + ?grant=...   │  - Upload Queue & Sniffer    │
│  VLC / Web / Android    │ ◄─────────────────────────► └──────────────┬───────────────┘
└─────────────────────────┘                                            │
                                                        Bearer Token   │ 127.0.0.1:8099
                                                        (0600 secret)  ▼
                                                        ┌──────────────────────────────┐
                                                        │  Rust Core (tg-rust-core)    │
                                                        │  - axum HTTP Range Server    │
                                                        │  - grammers MTProto Pool     │
                                                        │  - Bounded Memory Cache      │
                                                        │  - Adaptive AIMD Pacing      │
                                                        └──────────────────────────────┘
```

## Components

- **`rust_core/` (`tg-rust-core`)**: Handles byte-range video streaming, multi-account DC routing, single-flight chunk deduplication, bounded LRU caching, and rate pacing.
- **`backend/`**: FastAPI + Socket.IO server managing Telegram authentication (QR, phone, OTP, 2FA), chat/media indexing, upload jobs, SQLite persistence (`history.db`, `tg_power_suite.db`), playback grant signing/revocation, and Rust daemon lifecycle supervision.
- **`frontend-reui/`**: React 19 + TypeScript + Vite + Tailwind CSS + ReUI interface with Cinema browser, Management Dashboard, Uploader, Channel Sniffer, and Settings.
- **`android/`**: Native Android Kotlin app with embedded `tg_core_rust` library.
