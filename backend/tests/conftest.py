"""Pytest configuration ensuring explicit SQLite test isolation and global state restoration."""

import atexit
import os
import shutil
import sys
import tempfile
from typing import Any, Dict, Generator

import pytest

if os.getenv("RUN_LIVE_MYSQL_TESTS", "").strip().lower() not in ("1", "true", "yes", "on"):
    os.environ.setdefault("TESTING", "1")

if os.getenv("RUN_LIVE_SILICONFLOW_TESTS", "").strip().lower() not in ("1", "true", "yes", "on"):
    os.environ["EMBEDDING_PROVIDER"] = "local_semantic"
    os.environ["EMBEDDING_API_BASE"] = ""
    os.environ["EMBEDDING_API_KEY"] = ""
    os.environ["RERANK_PROVIDER"] = "auto"
    os.environ["RERANK_API_BASE"] = ""
    os.environ["RERANK_API_KEY"] = ""
    _TEST_QDRANT_DIR = tempfile.mkdtemp(prefix="enterprise_ai_test_qdrant_")
    os.environ["QDRANT_STORAGE_PATH"] = _TEST_QDRANT_DIR

    def _cleanup_test_qdrant_dir() -> None:
        shutil.rmtree(_TEST_QDRANT_DIR, ignore_errors=True)

    atexit.register(_cleanup_test_qdrant_dir)

_MISSING = object()


@pytest.fixture(autouse=True)
def _restore_global_session_and_overrides() -> Generator[None, None, None]:
    """Snapshots and restores SessionLocal bindings and FastAPI dependency overrides around each test."""
    session_snapshots: Dict[str, Any] = {}
    for mod_name, mod in list(sys.modules.items()):
        if mod is not None and mod_name.startswith("backend.") and not mod_name.startswith("backend.tests."):
            session_snapshots[mod_name] = mod.__dict__.get("SessionLocal", _MISSING)

    main_mod = sys.modules.get("backend.main")
    orig_overrides = dict(main_mod.app.dependency_overrides) if main_mod is not None else None

    try:
        yield
    finally:
        # Restore SessionLocal on all loaded backend modules (including those imported during the test)
        for mod_name, mod in list(sys.modules.items()):
            if mod is not None and mod_name.startswith("backend.") and not mod_name.startswith("backend.tests."):
                if mod_name in session_snapshots:
                    prev_val = session_snapshots[mod_name]
                    if prev_val is _MISSING:
                        mod.__dict__.pop("SessionLocal", None)
                    else:
                        setattr(mod, "SessionLocal", prev_val)
                elif mod_name in (
                    "backend.api.v1.approval",
                    "backend.tools.impl.purchase_tools",
                ):
                    # Legacy tests attach SessionLocal directly to modules that do not define it
                    mod.__dict__.pop("SessionLocal", None)

        main_after = sys.modules.get("backend.main")
        if main_after is not None:
            main_after.app.dependency_overrides.clear()
            if orig_overrides:
                main_after.app.dependency_overrides.update(orig_overrides)
