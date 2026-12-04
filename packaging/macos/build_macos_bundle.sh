#!/usr/bin/env bash
set -euo pipefail

VERSION="${1:-1.0.1}"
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

pyinstaller --noconfirm --onedir --windowed \
  --name "TeleVortex" \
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
