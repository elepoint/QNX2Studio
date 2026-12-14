"""Observation helpers: read the two Conv1 signals from LIVE_QNX (qpp_adaptor) or MOCK_QNX (files)."""
from __future__ import annotations

import os
import time
from pathlib import Path

import httpx

from . import projects
from .projects import ProjectError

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


# ---- access mode (C3) ---------------------------------------------------------------

OBSERVE, CONTROL = "OBSERVE", "CONTROL"
_last_good: dict = {}


def host_mode() -> str:
    """Explicit host policy from QNX2STUDIO_ACCESS_MODE; anything unknown fails closed to OBSERVE."""
    return CONTROL if os.environ.get("QNX2STUDIO_ACCESS_MODE", "").strip().upper() == CONTROL else OBSERVE


def adaptor_post(endpoint: str, payload: dict, timeout: float = 3.0) -> tuple[int, dict]:
    response = httpx.post(f"{adaptor_url()}/api/{endpoint}", json=payload, timeout=timeout, trust_env=False)
    try:
        body = response.json()
    except ValueError:
        body = {"ok": False, "reason": "INVALID_TARGET_RESPONSE"}
    return response.status_code, body


def target_access_mode() -> str | None:
    try:
        return adaptor_get("health", 1.0).get("access_mode")
    except (httpx.HTTPError, ValueError):
        return None


def check_write_allowed() -> None:
    """Gate for every request that can change the target. Never switches modes by itself."""
    host = host_mode()
    if host != CONTROL:
        raise ProjectError(409, "READ_ONLY_OBSERVE_MODE", host_mode=host, target_mode=None)
    target = target_access_mode()
    if target != CONTROL:
        raise ProjectError(409, "ACCESS_MODE_MISMATCH", host_mode=host, target_mode=target or "UNKNOWN")


def observe_conv1(project_id: str, target: str) -> dict:
    """One payload for canvas and panel: both bound signals, no controller query, no State needed."""
    if target not in (LIVE, MOCK):
        raise ProjectError(400, "INVALID_TARGET")
    root = projects.project_dir(project_id)
    pre_active = projects.get_session_run(project_id, target)
    expected_run = (pre_active["project_id"], pre_active["run_id"]) if pre_active else None
    reading = read_live_signals() if target == LIVE else read_mock_signals(root)
    keys = ("queue_depth", "target_speed_pct")
    memo_key = (project_id, target)
    runs = [r for r in projects.list_runs(project_id) if r["target"] == target]
    latest = runs[-1] if runs else None
    if reading["connection"] == "CONNECTED":
        _last_good[memo_key] = {"observed_at": reading["observed_at"], **{k: reading[k] for k in keys}}
        signals = {k: reading[k] for k in keys}
        last = None
        active = projects.get_session_run(project_id, target)
        post_run = (active["project_id"], active["run_id"]) if active else None
        concurrent_change = post_run is not None and post_run != expected_run
        q_sig, s_sig = signals["queue_depth"], signals["target_speed_pct"]
        if active and not active["invalidated"] and not concurrent_change:
            if (q_sig["state"] != "VALID" or s_sig["state"] != "VALID"
                    or q_sig["value"] != active["queue_depth"]
                    or s_sig["value"] != active["target_speed_pct"]):
                projects.invalidate_session_run(project_id, target, "SIGNAL_CHANGED", expected_run)
                active = projects.get_session_run(project_id, target)
    else:
        if expected_run is not None:
            projects.invalidate_session_run(project_id, target, "RECONNECTED_UNVERIFIED", expected_run)
        active = projects.get_session_run(project_id, target)
        post_run = (active["project_id"], active["run_id"]) if active else None
        concurrent_change = post_run is not None and post_run != expected_run
        last = _last_good.get(memo_key)
        # Disconnected: the live value is cleared, the last good observation stays labelled as past.
        signals = {k: dict(reading[k], state="STALE" if last else "ERROR",
                           last_observed_raw=last[k]["raw"] if last else None,
                           last_observed_at=last["observed_at"] if last else None) for k in keys}
    current_sha = projects.read_source(project_id)["sha256"]
    q_sig = signals["queue_depth"]
    speed = signals["target_speed_pct"]
    if reading["connection"] != "CONNECTED":
        attribution = {"status": "DISCONNECTED", "run_id": None}
    elif speed["state"] != "VALID":
        attribution = {"status": "WAITING", "run_id": None}
    elif (active and active["project_id"] == project_id and latest and active["run_id"] == latest["run_id"]
          and active["invalidated"] and active["invalidate_reason"] == "RECONNECTED_UNVERIFIED"):
        # The link came back and no newer run exists: a leftover value is not a new result.
        attribution = {"status": "RECONNECTED_UNVERIFIED", "run_id": None}
    elif (not concurrent_change and active and not active["invalidated"] and active["project_id"] == project_id and latest
          and active["run_id"] == latest["run_id"] and latest.get("status") == "ok"
          and latest.get("value_attributed_to_run") and active["queue_depth"] is not None
          and q_sig["state"] == "VALID" and q_sig["value"] == active["queue_depth"]
          and speed["value"] == active["target_speed_pct"]):
        attribution = {"status": "RUN_CONFIRMED", "run_id": latest["run_id"], "build_id": latest["build_id"]}
        if isinstance(latest.get("input_published"), bool):
            attribution["input_published"] = latest["input_published"]
    else:
        attribution = {"status": "OBSERVED_ONLY", "run_id": None}  # "Observed value - run unconfirmed"
    return {
        "project_id": project_id, "target": target,
        "access_mode": {"host": host_mode(), "target": reading.get("access_mode")},
        "connection": reading["connection"], "observed_at": reading["observed_at"],
        "last_observed_at": last["observed_at"] if last else None,
        "controller_status": "NOT_QUERIED", "signals": signals, "run_attribution": attribution,
        "last_run_id": latest["run_id"] if latest else None,
        "source_dirty": bool(latest and latest["source_sha256"] != current_sha),
    }

TARGETS = (LIVE, MOCK)
