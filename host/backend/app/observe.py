"""Observation helpers: read the two Conv1 signals from LIVE_QNX (qpp_adaptor) or MOCK_QNX (files)."""
from __future__ import annotations

import os
import time
from pathlib import Path

import httpx

LIVE = "LIVE_QNX"
MOCK = "MOCK_QNX"
QUEUE_PATH = "/dev/twin/Lab/Conv1/QueueDepth"
SPEED_PATH = "/dev/twin/Lab/Conv1/TargetSpeedPct"


def adaptor_url() -> str:
    return os.environ.get("QNX_ADAPTOR_URL", "http://127.0.0.1:1502").rstrip("/")


def adaptor_get(endpoint: str, timeout: float = 2.0) -> dict:
    """GET one adaptor endpoint; raises httpx.HTTPError / ValueError on failure."""
    response = httpx.get(f"{adaptor_url()}/api/{endpoint}", timeout=timeout, trust_env=False)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("adaptor returned a non-object")
    return data


def _classify(raw: str | None) -> dict:
    """UNPUBLISHED (empty) and a real 0 are different states."""
    if raw is None:
        return {"state": "MISSING", "raw": None, "value": None}
    raw = raw.strip()
    if raw == "":
        return {"state": "UNPUBLISHED", "raw": "", "value": None}
    try:
        return {"state": "VALID", "raw": raw, "value": int(raw)}
    except ValueError:
        return {"state": "ERROR", "raw": raw, "value": None}


def read_live_signals() -> dict:
    """Pick exactly the two bound paths from GET /api/signals (never /api/status)."""
    observed_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    try:
        data = adaptor_get("signals")
        rows = {row.get("path"): row for row in data.get("signals", []) if isinstance(row, dict)}
    except (httpx.HTTPError, ValueError) as exc:
        err = {"state": "ERROR", "raw": None, "value": None}
        return {"connection": "DISCONNECTED", "error": type(exc).__name__, "observed_at": observed_at,
                "access_mode": None, "queue_depth": dict(err, path=QUEUE_PATH),
                "target_speed_pct": dict(err, path=SPEED_PATH)}
    out = {"connection": "CONNECTED", "observed_at": observed_at, "access_mode": data.get("access_mode")}
    for key, path in (("queue_depth", QUEUE_PATH), ("target_speed_pct", SPEED_PATH)):
        row = rows.get(path)
        out[key] = dict(_classify(None if row is None else str(row.get("value", ""))), path=path)
    return out


def mock_io_dir(project_dir: Path) -> Path:
    folder = project_dir / "mock_io"
    folder.mkdir(exist_ok=True)
    for name in ("queue_depth.txt", "target_speed_pct.txt"):
        (folder / name).touch(exist_ok=True)
    return folder


def read_mock_signals(project_dir: Path) -> dict:
    folder = mock_io_dir(project_dir)
    out = {"connection": "CONNECTED", "observed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "access_mode": "OBSERVE"}
    for key, name, path in (("queue_depth", "queue_depth.txt", QUEUE_PATH),
                            ("target_speed_pct", "target_speed_pct.txt", SPEED_PATH)):
        out[key] = dict(_classify((folder / name).read_text(encoding="ascii", errors="replace")), path=path)
    return out
