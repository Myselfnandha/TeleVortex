#!/usr/bin/env bash
set -euo pipefail

VERSION="${1:-1.1.0}"
ARCH_LABEL="${2:-arm64}"
RUST_TARGET="${3:-aarch64-apple-darwin}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="${ROOT_DIR}/dist"
RUST_BIN="${ROOT_DIR}/rust_core/target/${RUST_TARGET}/release/tg-rust-core"

if [ ! -x "${RUST_BIN}" ]; then
  echo "Missing executable Rust binary at ${RUST_BIN}" >&2
  exit 1
fi

rm -rf "${OUT_DIR}/pyi-build" "${OUT_DIR}/pyi-dist" "${OUT_DIR}/TeleVortex.app"
mkdir -p "${OUT_DIR}"

ICON_ARG=()
PNG_ICON="${ROOT_DIR}/assets/tg-power-suite.png"
ICNS_ICON="${OUT_DIR}/TeleVortex.icns"
if [ -f "${PNG_ICON}" ] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
  ICONSET="${OUT_DIR}/TeleVortex.iconset"
  rm -rf "${ICONSET}"
  mkdir -p "${ICONSET}"
  for sz in 16 32 64 128 256; do
    sips -z "${sz}" "${sz}" "${PNG_ICON}" --out "${ICONSET}/icon_${sz}x${sz}.png" >/dev/null
    dbl=$((sz * 2))
    sips -z "${dbl}" "${dbl}" "${PNG_ICON}" --out "${ICONSET}/icon_${sz}x${sz}@2x.png" >/dev/null
  done
  iconutil -c icns "${ICONSET}" -o "${ICNS_ICON}" && ICON_ARG=(--icon "${ICNS_ICON}")
fi

pyinstaller --noconfirm --onedir --windowed \
  --name "TeleVortex" \
  --osx-bundle-identifier "io.github.myselfnandha.televortex" \
  --distpath "${OUT_DIR}/pyi-dist" \
  --workpath "${OUT_DIR}/pyi-build" \
  "${ICON_ARG[@]}" \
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

APP_DIR="${OUT_DIR}/pyi-dist/TeleVortex.app"
if [ ! -d "${APP_DIR}" ]; then
  echo "Expected PyInstaller .app bundle at ${APP_DIR}" >&2
  exit 1
fi

# Verify binary help execution inside the app bundle
"${APP_DIR}/Contents/MacOS/TeleVortex" --help >/dev/null || true

DMG_PATH="${OUT_DIR}/TeleVortex-${VERSION}-macos-${ARCH_LABEL}.dmg"
hdiutil create -volname "TeleVortex" -srcfolder "${APP_DIR}" -ov -format UDZO "${DMG_PATH}"
echo "Built ${DMG_PATH}"
