# Security Policy

## Local-First Security Architecture

TeleVortex is designed as a single-user, local-first desktop and LAN media application:

1. **Loopback Binding by Default**:
   - The Python backend binds to `127.0.0.1:8088` and the Rust streaming core binds to `127.0.0.1:8099` by default.
   - Remote or proxied requests (including requests with `X-Forwarded-For`, `CF-Connecting-IP`, or `Forwarded` headers) are never treated as loopback.

2. **Zero-Configuration Installation-Scoped Secrets**:
   - On first startup, TeleVortex generates 256-bit random installation-scoped secrets in `backend/data/.app_auth_token` and `backend/data/.rust_core_token` with `0600` permissions.
   - Direct loopback browser requests automatically receive an `HttpOnly; SameSite=Lax` cookie (`tg_api_token`).
   - Python-to-Rust requests require `Authorization: Bearer <TG_RUST_CORE_AUTH_TOKEN>`.

3. **CSRF & Origin Protection**:
   - All state-mutating HTTP requests (`POST`, `PUT`, `DELETE`, `PATCH`) enforce `Sec-Fetch-Site` and `Origin` validation.

4. **Scoped, Expiring & Revocable Playback Grants**:
   - External players (such as VLC or mobile players via QR) receive short-lived capability tokens (`?grant=...`) scoped to a specific chat/message media item rather than the installation master token.
   - Revoked grants are persisted durably across restarts.

5. **Opt-In LAN Pairing**:
   - When `HOST=0.0.0.0` is explicitly configured for LAN usage, remote LAN devices cannot access the API or media anonymously.
   - LAN browsers must pair using a short-lived, one-time 6-digit pairing code generated from the local host UI (rate-limited against brute force).

## Reporting a Vulnerability

If you discover a security issue, please report it privately via GitHub Security Advisories or contact the repository maintainer before public disclosure. Do not include Telegram session files, `.env` files, or personal chat IDs in public issues.
