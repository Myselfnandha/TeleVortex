"""Shared pytest fixtures preventing unit tests from mutating production SQLite DBs or .env."""

import os
from pathlib import Path
import shutil
import pytest


@pytest.fixture(scope="session", autouse=True)
def _isolate_test_settings_store(tmp_path_factory: pytest.TempPathFactory):
    """Redirect app.config DB_PATH and ENV_FILE into a temporary pytest directory."""
    import app.config as cfg

    orig_db = getattr(cfg, "DB_PATH", None)
    orig_env = getattr(cfg, "ENV_FILE", None)

    tmp_dir: Path = tmp_path_factory.mktemp("tg_suite_test_state")
    test_db = tmp_dir / "history.db"
    test_env = tmp_dir / ".env"

    if orig_env and Path(orig_env).exists():
        shutil.copy2(orig_env, test_env)
    else:
        test_env.write_text("", encoding="utf-8")

    cfg.DB_PATH = test_db
    cfg.ENV_FILE = test_env
    # Reset module-level env mutations from collection-time test files (e.g. test_milestone_3_suite.py)
    os.environ["MULTI_TENANT_STREAMING_ENABLED"] = "false"
    os.environ["ENABLE_LEGACY_LOOPBACK"] = "true"
    try:
        yield
    finally:
        if orig_db is not None:
            cfg.DB_PATH = orig_db
        if orig_env is not None:
            cfg.ENV_FILE = orig_env


@pytest.fixture(autouse=True)
def _restore_runtime_config_defaults():
    """Restore runtime boolean feature flags and env vars mutated inside individual tests."""
    import app.config as cfg

    prev_turbo = cfg.ENABLE_MULTI_ACCOUNT_TURBO
    prev_adaptive = cfg.ADAPTIVE_MULTI_TURBO_ENABLED
    prev_mt = cfg.MULTI_TENANT_STREAMING_ENABLED
    prev_loopback = cfg.ENABLE_LEGACY_LOOPBACK
    prev_env_mt = os.environ.get("MULTI_TENANT_STREAMING_ENABLED")
    prev_env_lb = os.environ.get("ENABLE_LEGACY_LOOPBACK")
    try:
        yield
    finally:
        cfg.ENABLE_MULTI_ACCOUNT_TURBO = prev_turbo
        cfg.ADAPTIVE_MULTI_TURBO_ENABLED = prev_adaptive
        cfg.MULTI_TENANT_STREAMING_ENABLED = prev_mt
        cfg.ENABLE_LEGACY_LOOPBACK = prev_loopback
        if prev_env_mt is None:
            os.environ.pop("MULTI_TENANT_STREAMING_ENABLED", None)
        else:
            os.environ["MULTI_TENANT_STREAMING_ENABLED"] = prev_env_mt
        if prev_env_lb is None:
            os.environ.pop("ENABLE_LEGACY_LOOPBACK", None)
        else:
            os.environ["ENABLE_LEGACY_LOOPBACK"] = prev_env_lb
