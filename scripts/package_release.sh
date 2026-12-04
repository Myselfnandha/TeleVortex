#!/usr/bin/env bash
# ==============================================================================
# TG Power Suite — Release Packaging Script
# Generates clean, self-contained release distributions (.tar.gz and .zip)
# ==============================================================================

set -e

VERSION="${VERSION:-v3.2.5}"
DIST_DIR="dist"
PACKAGE_NAME="tg-power-suite-${VERSION}-universal"
TARGET_DIR="${DIST_DIR}/${PACKAGE_NAME}"

echo "📦 Packaging TG Power Suite ${VERSION}..."

# 1. Build React ReUI frontend bundle
if [ -d "frontend-reui" ] && command -v npm >/dev/null 2>&1; then
    echo "→ Building React ReUI frontend bundle..."
    (cd frontend-reui && (npm ci --no-audit || npm install --no-audit) && npm run build)
fi

# 2. Build Rust core accelerator when cargo toolchain is available
if [ -d "rust_core" ] && command -v cargo >/dev/null 2>&1; then
    echo "→ Building Rust core accelerator (release)..."
    cargo build --release --manifest-path rust_core/Cargo.toml || true
fi

rm -rf "${DIST_DIR}"
mkdir -p "${TARGET_DIR}/frontend-reui" "${TARGET_DIR}/rust_core"

# 3. Copy Core Engine, UI, Rust Core & Platform Launchers
echo "→ Copying backend, frontend-reui/dist, rust_core, assets, launchers and documentation..."
cp -r backend "${TARGET_DIR}/"
[ -d "frontend-reui/dist" ] && cp -r frontend-reui/dist "${TARGET_DIR}/frontend-reui/dist"
[ -d "frontend" ] && cp -r frontend "${TARGET_DIR}/" || true
cp rust_core/Cargo.toml rust_core/Cargo.lock "${TARGET_DIR}/rust_core/"
cp -r rust_core/src "${TARGET_DIR}/rust_core/src"
if [ -f "rust_core/target/release/tg-rust-core" ]; then
    mkdir -p "${TARGET_DIR}/rust_core/target/release"
    cp "rust_core/target/release/tg-rust-core" "${TARGET_DIR}/rust_core/target/release/tg-rust-core"
fi
if [ -f "rust_core/target/release/tg-rust-core.exe" ]; then
    mkdir -p "${TARGET_DIR}/rust_core/target/release"
    cp "rust_core/target/release/tg-rust-core.exe" "${TARGET_DIR}/rust_core/target/release/tg-rust-core.exe"
fi
cp -r assets "${TARGET_DIR}/"
cp -r linux "${TARGET_DIR}/"
cp -r windows "${TARGET_DIR}/"
cp -r scripts "${TARGET_DIR}/"
[ -f "alembic.ini" ] && cp alembic.ini "${TARGET_DIR}/" || true
cp Dockerfile "${TARGET_DIR}/"
cp docker-compose.yml "${TARGET_DIR}/"
cp README.md "${TARGET_DIR}/"
cp .gitignore "${TARGET_DIR}/"

# 4. Privacy & Cache Cleaning (Never leak sessions, tokens, keys, DBs, or temporary files)
echo "→ Cleaning cache, secrets, session tokens, and local artifacts..."
find "${TARGET_DIR}" -type d \( -name "__pycache__" -o -name ".pytest_cache" -o -name ".vscode" \) -exec rm -rf {} +
find "${TARGET_DIR}" -type f \( \
    -name "*.pyc" -o \
    -name "*.session" -o \
    -name "*.session-journal" -o \
    -name "*.db" -o \
    -name "*.db-wal" -o \
    -name "*.db-shm" -o \
    -name ".env" -o \
    -name ".session_master_key" -o \
    -name ".playback_signing_secret" -o \
    -name ".rust_core_token" -o \
    -name ".rust_core_env" -o \
    -name "admin_bootstrap_token.txt" -o \
    -name "revoked_playback_grants.json" -o \
    -name "chats_cache*.json" -o \
    -name "*.log*" -o \
    -name "*.pid" \
\) -delete
find "${TARGET_DIR}/backend/downloads" -mindepth 1 ! -name ".gitkeep" -delete 2>/dev/null || true
find "${TARGET_DIR}/backend/temp_uploads" -mindepth 1 ! -name ".gitkeep" -delete 2>/dev/null || true
rm -rf "${TARGET_DIR}/backend/backup/keys" "${TARGET_DIR}/backend/backup/archives" "${TARGET_DIR}/backend/backups"

# 5. Create Tarball & Zip Distributions
cd "${DIST_DIR}"
echo "→ Compressing .tar.gz archive..."
tar -czvf "${PACKAGE_NAME}.tar.gz" "${PACKAGE_NAME}" > /dev/null

echo "→ Compressing .zip archive..."
python3 -c "import shutil; shutil.make_archive('${PACKAGE_NAME}', 'zip', '.', '${PACKAGE_NAME}')"

echo ""
echo "✅ Release packages successfully created in ${DIST_DIR}/:"
ls -lh *.tar.gz *.zip

cd ..
