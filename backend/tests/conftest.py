"""Test setup.

The data directory is redirected before any app module is imported, because the
engine and settings are built at import time. Nothing here touches a real .env
file or the developer's data directory.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="verity-tests-"))
os.environ["VERITY_DATA_DIR"] = str(_TMP)
os.environ.setdefault("VERITY_APP_ENV", "test")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def data_dir() -> Path:
    return _TMP


@pytest.fixture(scope="session")
def client():
    from app.db import create_all
    from app.main import app

    create_all()
    with TestClient(app) as c:
        yield c
