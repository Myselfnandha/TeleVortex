# Sync & Messaging v2 (RC3) — Production Cutover & Rollback Runbook (WS-7)

**Pinned Qualified Release Commit (RC3 Runtime):** `bf7649964b76f434ac68735011af7bd66f319f8c` (`feat/sync-messaging-v2`)  
**RC3 Qualification Report:** [SYNC_V2_RC3_HOTFIX_QUALIFICATION.md](file:///home/nandha/Desktop/desktop/TG_TOOL/docs/sync_v2/SYNC_V2_RC3_HOTFIX_QUALIFICATION.md) (`7650cab9d7e75b800763da1151545ed39bb2e78a` + cutover doc update)  
**Verified Rollback Baseline Commit:** `cceef690f1cdb826d0273a99760db19c52903feb` (`baseline/pre-sync-v2-wip`)  
**Isolated Dry-Run Verification:** `PASSED` on pre-cutover snapshot (`PRAGMA integrity_check == ok`, `-OO` `/api/system/health == {"status": "ok"}`, `backup_ms = 164.51 ms`, rollback + post-cutover write preservation verified; RC3 lossless replay + `telethon==1.45.0` clean lock verified in [SYNC_V2_RC3_HOTFIX_QUALIFICATION.md](file:///home/nandha/Desktop/desktop/TG_TOOL/docs/sync_v2/SYNC_V2_RC3_HOTFIX_QUALIFICATION.md)).

---

## 1. Affected Databases, Credentials & Systemd Units

### SQLite Databases & State Files (`backend/data/`)
- `backend/data/history.db` (`19,165,184` B observed pre-cutover; unmigrated `255` cache rows)
- `backend/data/tg_power_suite.db` (`110,592` B; playback & folder watcher state)
- `backend/data/tg_power_suite_v3.db` (`266,240` B + `-wal`/`-shm`; v3 accounts/sessions/vault)
- `backend/data/chats_cache.json` (`1,040` B current live snapshot)
- `backend/sessions/tg_suite_user_session.session` & `tg_suite_secondary_session.session` (copy read-only before passing `--session-path`; NEVER open live `.session` concurrently!)

### User Systemd Services (`~/.config/systemd/user/`)
1. `tg-rust-core.service`: `/home/nandha/Desktop/desktop/TG_TOOL/rust_core/target/release/tg-rust-core` (`TG_DATA_DIR=/home/nandha/Desktop/desktop/TG_TOOL/backend/data`)
2. `tg-power-suite.service` (`After=tg-rust-core.service`, `Wants=tg-rust-core.service`): `/home/nandha/Desktop/desktop/TG_TOOL/venv/bin/python /home/nandha/Desktop/desktop/TG_TOOL/backend/run.py` with `PYTHONOPTIMIZE=2`, `LD_PRELOAD=/usr/lib/libjemalloc.so`
3. `tg-fdm-proxy.service` (optional companion tray bot, if enabled)

> [!WARNING]
> Check for manually launched daemons before systemd control (`ss -tlnp | grep -E '8088|8099'`). In the current host state, `tg-rust-core` was running manually on `127.0.0.1:8099` while `--user` systemd units were inactive. Ensure only ONE instance of `tg-power-suite` and `tg-rust-core` runs at cutover.

---

## 2. Step-by-Step Cutover Procedure

### Step 1 — Stop All Database Writers (Systemd Units + Manual Daemons)
```bash
cd /home/nandha/Desktop/desktop/TG_TOOL
systemctl --user stop tg-power-suite.service tg-rust-core.service || true
# Stop any manually launched tg-rust-core / backend processes holding data or ports 8088/8099:
pkill -TERM -f '/rust_core/target/release/tg-rust-core' || true
sleep 1
if ss -tlnp | grep -qE ':(8088|8099)\b'; then
  echo "ABORT: Port 8088 or 8099 still busy"
  ss -tlnp | grep -E ':(8088|8099)\b'
  exit 1
fi
echo "OK: 8088 and 8099 free; zero active writers"
```

### Step 2 — Create Fresh Consistent Timestamped Backup (Restrictive Permissions & Integrity Verification)
```bash
export CUTOVER_TS="$(date -u +%Y%m%d_%H%M%S)"
export PRE_CUTOVER_BACKUP_DIR="/home/nandha/Desktop/desktop/TG_TOOL/backend/data/backups/cutover_${CUTOVER_TS}"
mkdir -p -m 0700 "$PRE_CUTOVER_BACKUP_DIR"

./venv/bin/python - <<'PY'
import hashlib, json, os, shutil, sqlite3
from pathlib import Path

root = Path("/home/nandha/Desktop/desktop/TG_TOOL")
bkp = Path(os.environ["PRE_CUTOVER_BACKUP_DIR"])
data = root / "backend" / "data"

for db in ("history.db", "tg_power_suite.db", "tg_power_suite_v3.db"):
    src = data / db
    dst = bkp / db
    s = sqlite3.connect(str(src))
    d = sqlite3.connect(str(dst))
    s.backup(d)
    s.close(); d.close()
    os.chmod(dst, 0o600)
    chk = sqlite3.connect(str(dst)).execute("PRAGMA integrity_check;").fetchone()[0]
    assert chk == "ok", f"Backup integrity_check failed for {db}: {chk}"

shutil.copy2(data / "chats_cache.json", bkp / "chats_cache.json")
os.chmod(bkp / "chats_cache.json", 0o600)
# Snapshot session read-only for offline entity resolution
sess_ro = bkp / "tg_suite_user_session.session.ro"
shutil.copy2(root / "backend" / "sessions" / "tg_suite_user_session.session", sess_ro)
os.chmod(sess_ro, 0o600)

hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(bkp.iterdir())}
manifest = {
    "cutover_ts": os.environ["CUTOVER_TS"],
    "backup_dir": str(bkp),
    "runtime_commit": "bf7649964b76f434ac68735011af7bd66f319f8c",
    "rollback_baseline": "cceef690f1cdb826d0273a99760db19c52903feb",
    "files_sha256": hashes,
}
manifest_path = bkp / "MANIFEST.json"
manifest_path.write_text(json.dumps(manifest, indent=2))
os.chmod(manifest_path, 0o600)
print("VERIFIED_BACKUP_DIR=", bkp)
print("MANIFEST_PATH=", manifest_path)
PY
```

### Step 3 — Verify Pinned Commit (`bf7649964b76f434ac68735011af7bd66f319f8c`) & Build Frontend
```bash
git diff --exit-code bf7649964b76f434ac68735011af7bd66f319f8c -- backend/ frontend-reui/
(cd frontend-reui && npx tsc --noEmit && npm run lint && npm run build)
```

### Step 4 — Execute Transactional Cache Migration Against Live `history.db`
*(Passes the **copied** `.session.ro` snapshot and explicit `--account-id 6161427514`; abort immediately if `returncode != 0`, `PRAGMA integrity_check != ok`, or `quarantined_total_videos != 910`.)*
```bash
PYTHONPATH=backend ./venv/bin/python -OO -m app.services.sync_migration \
  --db-path /home/nandha/Desktop/desktop/TG_TOOL/backend/data/history.db \
  --account-id 6161427514 \
  --session-path "$PRE_CUTOVER_BACKUP_DIR/tg_suite_user_session.session.ro" \
  --chats-cache /home/nandha/Desktop/desktop/TG_TOOL/backend/data/chats_cache.json \
  --no-backup

# Re-run once to assert idempotent_noop=true & verify quarantine/canonical integrity
PYTHONPATH=backend ./venv/bin/python -OO -m app.services.sync_migration \
  --db-path /home/nandha/Desktop/desktop/TG_TOOL/backend/data/history.db \
  --account-id 6161427514 \
  --session-path "$PRE_CUTOVER_BACKUP_DIR/tg_suite_user_session.session.ro" \
  --chats-cache /home/nandha/Desktop/desktop/TG_TOOL/backend/data/chats_cache.json \
  --no-backup

./venv/bin/python - <<'PY'
import sqlite3
c = sqlite3.connect("backend/data/history.db")
assert c.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
q_cnt, q_vids = c.execute("SELECT COUNT(*), COALESCE(SUM(video_count), 0) FROM cinema_videos_legacy_quarantine").fetchone()
overlap = c.execute("SELECT COUNT(*) FROM cinema_videos_cache c JOIN cinema_videos_legacy_quarantine q ON c.chat_id = q.chat_id").fetchone()[0]
print(f"POST_MIGRATION_OK quarantined_rows={q_cnt} quarantined_videos={q_vids} canonical_overlap={overlap}")
assert overlap == 0 and q_cnt == 16 and q_vids == 910
PY
```

### Step 5 — Start Services in Dependency Order & Verify Single-Instance Health
```bash
systemctl --user start tg-rust-core.service
systemctl --user start tg-power-suite.service

# Confirm exactly one active instance of each service
systemctl --user status tg-rust-core.service tg-power-suite.service --no-pager

# Wait for loopback HTTP readiness & check authenticated sync/health endpoints
for i in $(seq 1 30); do
  curl -sf http://127.0.0.1:8088/api/system/health && break
  sleep 0.5
done
curl -sf http://127.0.0.1:8088/api/sync/status
```

---

## 3. Explicit Abort Conditions

Abort cutover and execute Section 4 Rollback immediately if **any** of the following occur:
1. Pre-cutover backup `PRAGMA integrity_check` returns anything other than `ok`.
2. Migration exits non-zero, drops non-empty valid rows (`junk_rows_removed` > expected `2`), or leaves unresolved bare IDs in `cinema_videos_cache`.
3. `tg-power-suite.service` fails startup under `PYTHONOPTIMIZE=2` or `/api/system/health` does not return `200 {"status": "ok"}` within 15s.
4. Any `AuthKeyDuplicatedError` occurs, `/api/sync/status` shows `sync_health == "degraded"`, or live smoke test (DM, Saved Messages, edit, delete, reconnect recovery) drops/duplicates messages or `p95` exceeds `500 ms`.

---

## 4. Non-Destructive Rollback Procedure (Preserves Post-Cutover User Data)

> [!CAUTION]
> **NEVER** restore an older historical backup (`pre_sync_v2_20261129_230528`) if cutover proceeded on newer DBs, and **NEVER** overwrite DBs without first preserving any post-cutover writes created after cutover started.

```bash
cd /home/nandha/Desktop/desktop/TG_TOOL
systemctl --user stop tg-power-suite.service tg-rust-core.service

# 1. Preserve post-cutover databases (restrictive perms) before restoring pre-cutover snapshot!
export ROLLBACK_PRESERVE_DIR="/home/nandha/Desktop/desktop/TG_TOOL/backend/data/backups/post_cutover_preserved_$(date -u +%Y%m%d_%H%M%S)"
mkdir -p "$ROLLBACK_PRESERVE_DIR"
chmod 0700 "$ROLLBACK_PRESERVE_DIR"
./venv/bin/python - <<'PY'
import os, sqlite3, shutil
from pathlib import Path
data = Path("/home/nandha/Desktop/desktop/TG_TOOL/backend/data")
pres = Path(os.environ["ROLLBACK_PRESERVE_DIR"])
for db in ("history.db", "tg_power_suite.db", "tg_power_suite_v3.db"):
    s = sqlite3.connect(str(data / db))
    d = sqlite3.connect(str(pres / db))
    s.backup(d); s.close(); d.close()
shutil.copy2(data / "chats_cache.json", pres / "chats_cache.json")
for f in pres.iterdir():
    if f.is_file():
        os.chmod(f, 0o600)
print("POST_CUTOVER_PRESERVED_IN=", pres)
PY

# 2. Restore from the exact fresh pre-cutover snapshot ($PRE_CUTOVER_BACKUP_DIR)
./venv/bin/python - <<'PY'
import json, hashlib, os
from pathlib import Path
bkp = Path(os.environ["PRE_CUTOVER_BACKUP_DIR"])
manifest = json.loads((bkp / "MANIFEST.json").read_text())
for fname, expected in manifest["files_sha256"].items():
    actual = hashlib.sha256((bkp / fname).read_bytes()).hexdigest()
    assert actual == expected, f"Backup checksum mismatch for {fname}"
print("PRE_CUTOVER_MANIFEST_VERIFIED_OK")
PY

PYTHONPATH=backend ./venv/bin/python -OO -m app.services.sync_migration \
  --db-path /home/nandha/Desktop/desktop/TG_TOOL/backend/data/history.db \
  --rollback-from "$PRE_CUTOVER_BACKUP_DIR/history.db"

./venv/bin/python - <<'PY'
import os, sqlite3, shutil
from pathlib import Path
bkp = Path(os.environ["PRE_CUTOVER_BACKUP_DIR"])
data = Path("/home/nandha/Desktop/desktop/TG_TOOL/backend/data")
for db in ("tg_power_suite.db", "tg_power_suite_v3.db"):
    s = sqlite3.connect(str(bkp / db))
    d = sqlite3.connect(str(data / db))
    s.backup(d); s.close(); d.close()
    assert sqlite3.connect(str(data / db)).execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
shutil.copy2(bkp / "chats_cache.json", data / "chats_cache.json")
print("ROLLBACK_DB_RESTORED_OK")
PY

# 3. Revert git code to rollback baseline & rebuild UI
git checkout cceef690f1cdb826d0273a99760db19c52903feb
(cd frontend-reui && npm run build)

# 4. Restart services in dependency order & verify baseline health
systemctl --user start tg-rust-core.service
systemctl --user start tg-power-suite.service
curl -sf http://127.0.0.1:8088/api/system/health
```
