#!/usr/bin/env bash
set -euo pipefail

VERSION="${1:-1.0.0}"
ARCH_LABEL="${2:-arm64}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="${ROOT_DIR}/dist"
APP_NAME="TeleVortex.app"
APP_DIR="${OUT_DIR}/${APP_NAME}"

rm -rf "${APP_DIR}"
mkdir -p "${APP_DIR}/Contents/MacOS" "${APP_DIR}/Contents/Resources/app/backend" "${APP_DIR}/Contents/Resources/app/frontend-reui"

cp -r "${ROOT_DIR}/backend/app" "${APP_DIR}/Contents/Resources/app/backend/"
cp "${ROOT_DIR}/backend/run.py" "${ROOT_DIR}/backend/requirements.txt" "${APP_DIR}/Contents/Resources/app/backend/"
[ -f "${ROOT_DIR}/alembic.ini" ] && cp "${ROOT_DIR}/alembic.ini" "${APP_DIR}/Contents/Resources/app/" || true
[ -d "${ROOT_DIR}/frontend-reui/dist" ] && cp -r "${ROOT_DIR}/frontend-reui/dist" "${APP_DIR}/Contents/Resources/app/frontend-reui/dist" || true
cp "${ROOT_DIR}/rust_core/target/release/tg-rust-core" "${APP_DIR}/Contents/MacOS/tg-rust-core"
chmod +x "${APP_DIR}/Contents/MacOS/tg-rust-core"

cat > "${APP_DIR}/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>TeleVortex</string>
  <key>CFBundleDisplayName</key><string>TeleVortex</string>
  <key>CFBundleIdentifier</key><string>io.televortex.desktop</string>
  <key>CFBundleVersion</key><string>${VERSION}</string>
  <key>CFBundleShortVersionString</key><string>${VERSION}</string>
  <key>CFBundleExecutable</key><string>TeleVortex</string>
  <key>CFBundlePackageType</key><string>APPL</string>
</dict>
</plist>
EOF

cat > "${APP_DIR}/Contents/MacOS/TeleVortex" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
RES="${HERE}/../Resources/app"
export PATH="${HERE}:${PATH}"
cd "${RES}/backend"
exec python3 run.py "$@"
EOF
chmod +x "${APP_DIR}/Contents/MacOS/TeleVortex"

if command -v hdiutil >/dev/null 2>&1; then
  DMG_PATH="${OUT_DIR}/TeleVortex-${VERSION}-macos-${ARCH_LABEL}.dmg"
  hdiutil create -volname "TeleVortex" -srcfolder "${APP_DIR}" -ov -format UDZO "${DMG_PATH}"
  echo "Built ${DMG_PATH}"
else
  tar -czf "${OUT_DIR}/TeleVortex-${VERSION}-macos-${ARCH_LABEL}.app.tar.gz" -C "${OUT_DIR}" "${APP_NAME}"
fi
