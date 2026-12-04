#!/usr/bin/env bash
set -euo pipefail

VERSION="${1:-1.0.1}"
ARCH="${2:-amd64}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="${ROOT_DIR}/dist"
RUST_BIN="${ROOT_DIR}/rust_core/target/release/tg-rust-core"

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

# 1. Build .deb package
DEB_STAGE="${OUT_DIR}/televortex_${VERSION}_${ARCH}"
rm -rf "${DEB_STAGE}"
mkdir -p "${DEB_STAGE}/DEBIAN" "${DEB_STAGE}/opt/televortex" "${DEB_STAGE}/usr/bin" "${DEB_STAGE}/usr/share/applications" "${DEB_STAGE}/usr/share/icons/hicolor/256x256/apps"
cp -a "${OUT_DIR}/pyi-dist/televortex/." "${DEB_STAGE}/opt/televortex/"
[ -f "${ROOT_DIR}/assets/tg-power-suite.png" ] && cp "${ROOT_DIR}/assets/tg-power-suite.png" "${DEB_STAGE}/usr/share/icons/hicolor/256x256/apps/televortex.png" || true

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
Architecture: ${ARCH}
Maintainer: TeleVortex Contributors
Description: Local-first Telegram media streaming, turbo uploader, and cinema suite
EOF

dpkg-deb --build "${DEB_STAGE}" "${OUT_DIR}/TeleVortex-${VERSION}-linux-x86_64.deb"

# 2. Build AppImage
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
  ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 appimagetool "${APPDIR}" "${OUT_DIR}/TeleVortex-${VERSION}-linux-x86_64.AppImage"
fi
