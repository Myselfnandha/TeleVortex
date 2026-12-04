#!/usr/bin/env bash
set -euo pipefail

VERSION="${1:-1.0.0}"
ARCH="${2:-amd64}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="${ROOT_DIR}/dist"
STAGE="${OUT_DIR}/televortex_${VERSION}_${ARCH}"

rm -rf "${STAGE}"
mkdir -p "${STAGE}/DEBIAN" \
         "${STAGE}/opt/televortex/backend" \
         "${STAGE}/opt/televortex/frontend-reui" \
         "${STAGE}/opt/televortex/rust_core/target/release" \
         "${STAGE}/usr/bin" \
         "${STAGE}/usr/share/applications"

cp -r "${ROOT_DIR}/backend/app" "${STAGE}/opt/televortex/backend/"
cp "${ROOT_DIR}/backend/run.py" "${ROOT_DIR}/backend/requirements.txt" "${STAGE}/opt/televortex/backend/"
[ -f "${ROOT_DIR}/alembic.ini" ] && cp "${ROOT_DIR}/alembic.ini" "${STAGE}/opt/televortex/" || true
[ -d "${ROOT_DIR}/frontend-reui/dist" ] && cp -r "${ROOT_DIR}/frontend-reui/dist" "${STAGE}/opt/televortex/frontend-reui/dist" || true
cp "${ROOT_DIR}/rust_core/target/release/tg-rust-core" "${STAGE}/opt/televortex/rust_core/target/release/tg-rust-core"
chmod +x "${STAGE}/opt/televortex/rust_core/target/release/tg-rust-core"
cp "${ROOT_DIR}/.env.example" "${STAGE}/opt/televortex/.env.example"

cat > "${STAGE}/usr/bin/televortex" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
APP_DIR="/opt/televortex"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/televortex"
mkdir -p "${DATA_HOME}"
if [ ! -f "${DATA_HOME}/.env" ] && [ -f "${APP_DIR}/.env.example" ]; then
  cp "${APP_DIR}/.env.example" "${DATA_HOME}/.env"
fi
export PATH="${APP_DIR}/rust_core/target/release:${PATH}"
cd "${APP_DIR}/backend"
if [ -x "${APP_DIR}/venv/bin/python3" ]; then
  exec "${APP_DIR}/venv/bin/python3" run.py "$@"
else
  exec python3 run.py "$@"
fi
EOF
chmod 0755 "${STAGE}/usr/bin/televortex"

cat > "${STAGE}/usr/share/applications/televortex.desktop" <<'EOF'
[Desktop Entry]
Name=TeleVortex
Comment=Local-first Telegram Media Streaming & Turbo Suite
Exec=/usr/bin/televortex
Terminal=false
Type=Application
Categories=AudioVideo;Network;
EOF

cat > "${STAGE}/DEBIAN/control" <<EOF
Package: televortex
Version: ${VERSION}
Section: video
Priority: optional
Architecture: ${ARCH}
Maintainer: TeleVortex Contributors
Description: Local-first Telegram media streaming, turbo uploader, and cinema suite
EOF

mkdir -p "${OUT_DIR}"
dpkg-deb --build "${STAGE}" "${OUT_DIR}/televortex_${VERSION}_${ARCH}.deb"
echo "Built ${OUT_DIR}/televortex_${VERSION}_${ARCH}.deb"
