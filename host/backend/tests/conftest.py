import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@pytest.fixture()
def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("QNX2STUDIO_RUNTIME_DIR", str(tmp_path / "rt"))
    return tmp_path / "rt"


def make_client():
    """A fresh app module and client, simulating a backend restart."""
    for name in [n for n in sys.modules if n == "app" or n.startswith("app.")]:
        del sys.modules[name]
    main = importlib.import_module("app.main")
    return TestClient(main.app)
