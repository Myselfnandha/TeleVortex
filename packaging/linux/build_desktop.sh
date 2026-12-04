#!/usr/bin/env bash
set -euo pipefail

VERSION="${1:-1.1.0}"
DEB_ARCH="${2:-amd64}"
RUST_TARGET="${3:-}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="${ROOT_DIR}/dist"

if [ "${DEB_ARCH}" = "arm64" ] || [ "${DEB_ARCH}" = "aarch64" ]; then
  DEB_ARCH="arm64"
  ARCHIVE_ARCH="arm64"
  APPIMAGE_ARCH="aarch64"
else
  DEB_ARCH="amd64"
  ARCHIVE_ARCH="x86_64"
  APPIMAGE_ARCH="x86_64"
fi

if [ -n "${RUST_TARGET}" ]; then
  RUST_BIN="${ROOT_DIR}/rust_core/target/${RUST_TARGET}/release/tg-rust-core"
else
  RUST_BIN="${ROOT_DIR}/rust_core/target/release/tg-rust-core"
fi

if [ ! -x "${RUST_BIN}" ]; then
  echo "Missing executable Rust binary at ${RUST_BIN}" >&2
  exit 1
fi

rm -rf "${OUT_DIR}/pyi-build" "${OUT_DIR}/pyi-dist"
mkdir -p "${OUT_DIR}"

pyinstaller --noconfirm --onedir \
  --name "televortex" \
  --distpath "${OUT_DIR}/pyi-dist" \
  --workpath "${OUT_DIR}/pyi-build" \
  --paths "${ROOT_DIR}/backend" \
  --add-data "${ROOT_DIR}/frontend-reui/dist:frontend-reui/dist" \
  --add-data "${ROOT_DIR}/assets:assets" \
  --add-data "${ROOT_DIR}/alembic.ini:." \
  --add-binary "${RUST_BIN}:." \
  --hidden-import "engineio.async_drivers.asgi" \
  --hidden-import "uvicorn" \
  --hidden-import "telethon" \
  --hidden-import "cryptg" \
  --hidden-import "aiosqlite" \
  --hidden-import "sqlalchemy" \
  --hidden-import "alembic" \
  --hidden-import "app.main" \
  "${ROOT_DIR}/backend/run.py"

# Smoke-test frozen binary help output
"${OUT_DIR}/pyi-dist/televortex/televortex" --help >/dev/null

# 1. Build Portable Linux Archive (.tar.gz)
PORTABLE_DIR="${OUT_DIR}/TeleVortex-${VERSION}-linux-${ARCHIVE_ARCH}"
rm -rf "${PORTABLE_DIR}"
mkdir -p "${PORTABLE_DIR}"
cp -a "${OUT_DIR}/pyi-dist/televortex/." "${PORTABLE_DIR}/"
[ -f "${ROOT_DIR}/LICENSE" ] && cp "${ROOT_DIR}/LICENSE" "${PORTABLE_DIR}/" || true
[ -f "${ROOT_DIR}/README.md" ] && cp "${ROOT_DIR}/README.md" "${PORTABLE_DIR}/" || true
tar -C "${OUT_DIR}" -czf "${OUT_DIR}/TeleVortex-${VERSION}-linux-${ARCHIVE_ARCH}-portable.tar.gz" "TeleVortex-${VERSION}-linux-${ARCHIVE_ARCH}"

# 2. Build .deb package (with desktop entry, icon, and optional systemd user service)
DEB_STAGE="${OUT_DIR}/televortex_${VERSION}_${DEB_ARCH}"
rm -rf "${DEB_STAGE}"
mkdir -p \
  "${DEB_STAGE}/DEBIAN" \
  "${DEB_STAGE}/opt/televortex" \
  "${DEB_STAGE}/usr/bin" \
  "${DEB_STAGE}/usr/share/applications" \
  "${DEB_STAGE}/usr/share/icons/hicolor/256x256/apps" \
  "${DEB_STAGE}/usr/lib/systemd/user"
cp -a "${OUT_DIR}/pyi-dist/televortex/." "${DEB_STAGE}/opt/televortex/"
[ -f "${ROOT_DIR}/assets/tg-power-suite.png" ] && cp "${ROOT_DIR}/assets/tg-power-suite.png" "${DEB_STAGE}/usr/share/icons/hicolor/256x256/apps/televortex.png" || true
[ -f "${ROOT_DIR}/packaging/linux/televortex.service" ] && cp "${ROOT_DIR}/packaging/linux/televortex.service" "${DEB_STAGE}/usr/lib/systemd/user/televortex.service" || true

cat > "${DEB_STAGE}/usr/bin/televortex" <<'EOF'
#!/usr/bin/env bash
exec /opt/televortex/televortex --no-tray "$@"
EOF
chmod 0755 "${DEB_STAGE}/usr/bin/televortex"

cat > "${DEB_STAGE}/usr/share/applications/televortex.desktop" <<'EOF'
[Desktop Entry]
Name=TeleVortex
Comment=Local-first Telegram Media Streaming & Turbo Suite
Exec=/usr/bin/televortex
Icon=televortex
Terminal=false
Type=Application
Categories=AudioVideo;Network;
EOF

cat > "${DEB_STAGE}/DEBIAN/control" <<EOF
Package: televortex
Version: ${VERSION}
Section: video
Priority: optional
Architecture: ${DEB_ARCH}
Maintainer: TeleVortex Contributors
Recommends: vlc, ffmpeg
Description: Local-first Telegram media streaming, turbo uploader, and cinema suite
EOF

dpkg-deb --build "${DEB_STAGE}" "${OUT_DIR}/TeleVortex-${VERSION}-linux-${ARCHIVE_ARCH}.deb"

# 3. Build AppImage
APPDIR="${OUT_DIR}/TeleVortex.AppDir"
rm -rf "${APPDIR}"
mkdir -p "${APPDIR}/usr/bin" "${APPDIR}/usr/share/applications" "${APPDIR}/usr/share/icons/hicolor/256x256/apps"
cp -a "${OUT_DIR}/pyi-dist/televortex/." "${APPDIR}/usr/bin/"
[ -f "${ROOT_DIR}/assets/tg-power-suite.png" ] && cp "${ROOT_DIR}/assets/tg-power-suite.png" "${APPDIR}/televortex.png" && cp "${ROOT_DIR}/assets/tg-power-suite.png" "${APPDIR}/usr/share/icons/hicolor/256x256/apps/televortex.png" || true

cat > "${APPDIR}/televortex.desktop" <<'EOF'
[Desktop Entry]
Name=TeleVortex
Comment=Local-first Telegram Media Streaming & Turbo Suite
Exec=televortex
Icon=televortex
Terminal=false
Type=Application
Categories=AudioVideo;Network;
EOF
cp "${APPDIR}/televortex.desktop" "${APPDIR}/usr/share/applications/televortex.desktop"

cat > "${APPDIR}/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "${0}")")"
exec "${HERE}/usr/bin/televortex" --no-tray "$@"
EOF
chmod 0755 "${APPDIR}/AppRun"

if command -v appimagetool >/dev/null 2>&1; then
  ARCH="${APPIMAGE_ARCH}" APPIMAGE_EXTRACT_AND_RUN=1 appimagetool "${APPDIR}" "${OUT_DIR}/TeleVortex-${VERSION}-linux-${ARCHIVE_ARCH}.AppImage"
fi
