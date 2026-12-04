"""Shared pytest fixtures preventing unit tests from mutating production SQLite DBs or .env."""

import os
from pathlib import Path
import shutil
import pytest

# Ensure synthetic Telegram API credentials exist before any test imports app.config / app.telegram_client
os.environ.setdefault("TG_API_ID", "123456")
os.environ.setdefault("TG_API_HASH", "0123456789abcdef0123456789abcdef")


@pytest.fixture(scope="session", autouse=True)
def _isolate_test_settings_store(tmp_path_factory: pytest.TempPathFactory):
    """Redirect app.config DB_PATH, DATA_DIR and ENV_FILE into a temporary pytest directory."""
    import app.config as cfg
    import app.auth as auth_mod
    import app.telegram_client as tg_client_mod

    orig_db = getattr(cfg, "DB_PATH", None)
    orig_env = getattr(cfg, "ENV_FILE", None)
    orig_data = getattr(cfg, "DATA_DIR", None)

    tmp_dir: Path = tmp_path_factory.mktemp("tg_suite_test_state")
    test_db = tmp_dir / "history.db"
    test_env = tmp_dir / ".env"
    test_env.write_text("", encoding="utf-8")

    cfg.DB_PATH = test_db
    cfg.ENV_FILE = test_env
    cfg.DATA_DIR = tmp_dir
    cfg.API_ID = 123456
    cfg.API_HASH = "0123456789abcdef0123456789abcdef"
    tg_client_mod.API_ID = 123456
    tg_client_mod.API_HASH = "0123456789abcdef0123456789abcdef"
    cfg.ENABLE_LEGACY_LOOPBACK = True
    cfg.MULTI_TENANT_STREAMING_ENABLED = False
    auth_mod.API_AUTH_TOKEN = ""
    auth_mod.ENABLE_API_AUTH = False
    # Reset module-level env mutations from collection-time test files (e.g. test_milestone_3_suite.py)
    os.environ["TG_API_ID"] = "123456"
    os.environ["TG_API_HASH"] = "0123456789abcdef0123456789abcdef"
    os.environ["MULTI_TENANT_STREAMING_ENABLED"] = "false"
    os.environ["ENABLE_LEGACY_LOOPBACK"] = "true"
    os.environ.pop("API_AUTH_TOKEN", None)
    try:
        yield
    finally:
        if orig_db is not None:
            cfg.DB_PATH = orig_db
        if orig_env is not None:
            cfg.ENV_FILE = orig_env
        if orig_data is not None:
            cfg.DATA_DIR = orig_data


@pytest.fixture(autouse=True)
def _restore_runtime_config_defaults():
    """Restore runtime boolean feature flags and env vars mutated inside individual tests."""
    import app.config as cfg
    import app.auth as auth_mod
    import app.telegram_client as tg_client_mod

    prev_turbo = cfg.ENABLE_MULTI_ACCOUNT_TURBO
    prev_adaptive = cfg.ADAPTIVE_MULTI_TURBO_ENABLED
    prev_mt = cfg.MULTI_TENANT_STREAMING_ENABLED
    prev_loopback = cfg.ENABLE_LEGACY_LOOPBACK
    prev_tok = auth_mod.API_AUTH_TOKEN
    prev_enable_auth = auth_mod.ENABLE_API_AUTH
    prev_env_mt = os.environ.get("MULTI_TENANT_STREAMING_ENABLED")
    prev_env_lb = os.environ.get("ENABLE_LEGACY_LOOPBACK")
    try:
        yield
    finally:
        cfg.ENABLE_MULTI_ACCOUNT_TURBO = prev_turbo
        cfg.ADAPTIVE_MULTI_TURBO_ENABLED = prev_adaptive
        cfg.MULTI_TENANT_STREAMING_ENABLED = prev_mt
        cfg.ENABLE_LEGACY_LOOPBACK = prev_loopback
        auth_mod.API_AUTH_TOKEN = prev_tok
        auth_mod.ENABLE_API_AUTH = prev_enable_auth
        if prev_env_mt is None:
            os.environ.pop("MULTI_TENANT_STREAMING_ENABLED", None)
        else:
            os.environ["MULTI_TENANT_STREAMING_ENABLED"] = prev_env_mt
        if prev_env_lb is None:
            os.environ.pop("ENABLE_LEGACY_LOOPBACK", None)
        else:
            os.environ["ENABLE_LEGACY_LOOPBACK"] = prev_env_lb
