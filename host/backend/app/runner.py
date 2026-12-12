"""Build, deploy and run the learner app with fixed argument arrays (no shell, no free-form commands).

LIVE_QNX : qcc cross build, PuTTY pscp/plink to the QNX guest, real QPP signals.
MOCK_QNX : host gcc build of the same sources, plain files stand in for the two QPP signals.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from threading import Lock

from . import observe, projects
from .projects import ProjectError

LIVE, MOCK = observe.LIVE, observe.MOCK
TARGETS = (LIVE, MOCK)
STARTER_HINT = ("Open src/control.c, write choose_speed_pct(), delete the QNX2STUDIO_STARTER_TODO line, "
                "save, then build again.")
OUT_RE = re.compile(r"^[A-Za-z0-9_./?-]{1,200}$")
_busy = Lock()
_qnx_env: dict | None = None
_hostkeys: dict = {}


# ---- environment helpers ---------------------------------------------------

def _guest() -> dict:
    return {
        "host": os.environ.get("QNX2STUDIO_GUEST_HOST", "127.0.0.1"),
        "port": str(int(os.environ.get("QNX2STUDIO_GUEST_PORT", "2222"))),
        "user": os.environ.get("QNX2STUDIO_GUEST_USER", "qnxuser"),
        # Default is the documented credential of the local QNX Quick Start VM.
        "password": os.environ.get("QNX2STUDIO_GUEST_PASSWORD", "qnxuser"),
    }


def _putty(name: str) -> str:
    candidates = [Path(os.environ["PUTTY_DIR"]) / f"{name}.exe"] if os.environ.get("PUTTY_DIR") else []
    candidates.append(Path(r"C:\Program Files\PuTTY") / f"{name}.exe")
    for path in candidates:
        if path.is_file():
            return str(path)
    return shutil.which(name) or name


def qnx_env() -> dict:
    """Environment produced by the SDP script, captured once (never expanded on a shared cmd line)."""
    global _qnx_env
    if _qnx_env is None:
        windows = os.name == "nt"
        default = Path.home() / "qnx800" / ("qnxsdp-env.bat" if windows else "qnxsdp-env.sh")
        script = Path(os.environ.get("QNX_SDP_ENV") or default)
        if not script.is_file():
            raise ProjectError(503, "QNX_SDP_NOT_FOUND", hint="Set QNX_SDP_ENV to qnxsdp-env.bat / qnxsdp-env.sh")
        if windows:
            command = f'cmd.exe /d /s /c "call "{script}" >nul 2>&1 && set"'
            out = subprocess.run(command, capture_output=True, text=True, timeout=60).stdout
        else:
            out = subprocess.run(["bash", "-c", 'source "$1" >/dev/null 2>&1 && env', "_", str(script)],
                                 capture_output=True, text=True, timeout=60).stdout
        parsed = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        if not parsed:
            raise ProjectError(503, "QNX_SDP_ENV_EMPTY")
        _qnx_env = {**os.environ, **parsed}
    return _qnx_env


def _which(name: str, env: dict | None = None) -> str:
    path = (env or os.environ).get("PATH") or (env or os.environ).get("Path")
    return shutil.which(name, path=path) or name


def _mask_arg(index: int, item: str) -> str:
    """Keep host account paths out of stored evidence: local files and programs show only their file name."""
    if re.match(r"^[A-Za-z]:[\\/]", item) or item.startswith("\\\\") or (index == 0 and ("/" in item or "\\" in item)) \
            or item.startswith((str(Path.home()), str(projects.runtime_dir()))):
        return Path(item.replace("\\", "/")).name
    return item


def _redact(argv: list[str]) -> list[str]:
    out, skip = [], False
    for index, item in enumerate(argv):
        out.append("****" if skip else _mask_arg(index, item))
        skip = item == "-pw"
    return out


def _exec(stage: str, argv: list[str], *, env=None, cwd=None, timeout=60) -> dict:
    started = time.monotonic()
    try:
        done = subprocess.run(argv, capture_output=True, text=True, env=env, cwd=cwd, timeout=timeout,
                              shell=False, errors="replace")
        code, out, err = done.returncode, done.stdout, done.stderr
    except subprocess.TimeoutExpired:
        code, out, err = -2, "", f"timeout after {timeout}s"
    except OSError as exc:
        code, out, err = -1, "", f"{type(exc).__name__}: {exc}"
    return {"stage": stage, "argv": _redact(argv), "exit_code": code, "stdout": out[-4000:],
            "stderr": err[-4000:], "ok": code == 0, "seconds": round(time.monotonic() - started, 2)}


def _plink_prefix(extra: str = "plink") -> list[str]:
    g = _guest()
    key = (g["host"], g["port"])
    base = [_putty(extra), "-batch"]
    tail = ["-P", g["port"], "-pw", g["password"], f"{g['user']}@{g['host']}"]
    if key not in _hostkeys:
        probe_cmd = [_putty("plink"), "-batch"] + tail + ["true"]
        probe = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=20, errors="replace")
        match = re.search(r"SHA256:[A-Za-z0-9+/=]+", probe.stderr + probe.stdout)
        _hostkeys[key] = ["-hostkey", match.group(0)] if (probe.returncode != 0 and match) else []
    return base + _hostkeys[key] + tail


def _plink(stage: str, remote: str, timeout: int = 30) -> dict:
    return _exec(stage, _plink_prefix() + [remote], timeout=timeout)


def _pscp(stage: str, local: Path, remote: str) -> dict:
    g = _guest()
    argv = _plink_prefix("pscp")[:-1]  # drop user@host, pscp takes it in the target
    return _exec(stage, argv + [str(local), f"{g['user']}@{g['host']}:{remote}"], timeout=60)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _check_target(target: str) -> None:
    if target not in TARGETS:
        raise ProjectError(400, "INVALID_TARGET")


def _guard(fn):
    def wrapper(*args, **kwargs):
        if not _busy.acquire(blocking=False):
            raise ProjectError(409, "ANOTHER_OPERATION_ACTIVE")
        try:
            return fn(*args, **kwargs)
        finally:
            _busy.release()
    return wrapper


# ---- build + deploy ----------------------------------------------------------

@_guard
def build(project_id: str, target: str) -> dict:
    _check_target(target)
    src = projects.read_source(project_id)
    if src["is_starter_todo"]:
        raise ProjectError(422, "INCOMPLETE_STARTER", file=projects.EDITABLE_FILE,
                           function="choose_speed_pct", hint=STARTER_HINT)
    main_c = projects.read_source(project_id, "src/main.c")["content"]
    build_id = projects.new_build_id(project_id)
    folder = projects.project_dir(project_id) / "builds" / build_id
    folder.mkdir(parents=True)
    (folder / "control.c").write_text(src["content"], encoding="utf-8", newline="\n")
    (folder / "main.c").write_text(main_c, encoding="utf-8", newline="\n")
    record = {
        "build_id": build_id, "project_id": project_id, "target": target, "status": "building",
        "failed_stage": None, "source_sha256": src["sha256"], "binary_sha256": None,
        "binary_size": None, "remote_path": None, "commands": [],
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    if target == LIVE:
        env = qnx_env()
        out_name = "conv1_app"
        argv = [_which("qcc", env), "-Vgcc_ntox86_64", "-Wall", "-Wextra", "-O2",
                "main.c", "control.c", "-o", out_name]
    else:
        env = None
        out_name = "conv1_app_mock.exe" if os.name == "nt" else "conv1_app_mock"
        argv = [_which("gcc"), "-DQNX2STUDIO_MOCK_IO", "-Wall", "-Wextra", "-O2",
                "main.c", "control.c", "-o", out_name]
    compiled = _exec("compile", argv, env=env, cwd=folder, timeout=120)
    record["commands"].append(compiled)
    binary = folder / out_name
    if not compiled["ok"] or not binary.is_file():
        record.update(status="compile_failed", failed_stage="compile")
        projects.save_build(project_id, record, src["content"])
        return record
    record.update(binary_sha256=_sha256_file(binary), binary_size=binary.stat().st_size)

    if target == LIVE:
        remote_dir = f"/tmp/qnx2studio/{project_id}/{build_id}"
        remote = f"{remote_dir}/conv1_app"
        steps = [
            _plink("deploy_mkdir", f"mkdir -p {remote_dir}"),
        ]
        if steps[0]["ok"]:
            steps.append(_pscp("deploy_copy", binary, remote))
        if steps[-1]["ok"]:
            steps.append(_plink("deploy_chmod", f"chmod +x {remote} && ls -l {remote}"))
        if steps[-1]["ok"]:
            steps.append(_plink("deploy_verify", f"shasum -a 256 {remote}"))
        record["commands"].extend(steps)
        last = steps[-1]
        remote_sha = last["stdout"].split()[0] if last["ok"] and last["stdout"].split() else None
        if not last["ok"] or remote_sha != record["binary_sha256"]:
            record.update(status="deploy_failed", failed_stage=last["stage"] if not last["ok"] else "deploy_verify",
                          remote_sha256=remote_sha)
            projects.save_build(project_id, record, src["content"])
            return record
        record.update(remote_path=remote, remote_sha256=remote_sha)
    record["status"] = "ready"
    projects.save_build(project_id, record, src["content"])
    return record


# ---- run ----------------------------------------------------------------------

def _valid_queue(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 20:
        raise ProjectError(400, "INVALID_QUEUE_DEPTH", detail="queue_depth must be an integer 0..20")
    return value


def reset_mock(project_id: str) -> None:
    folder = observe.mock_io_dir(projects.project_dir(project_id))
    for name in ("queue_depth.txt", "target_speed_pct.txt"):
        (folder / name).write_text("", encoding="ascii")


def _pick_build(project_id: str, target: str, build_id: str | None) -> dict:
    if build_id is None:
        candidates = [b for b in projects.list_builds(project_id) if b["target"] == target]
        if not candidates:
            raise ProjectError(409, "NO_BUILD_FOR_TARGET", target=target)
        build_id = candidates[-1]["build_id"]
    build_rec = projects.get_build(project_id, build_id)
    if build_rec["target"] != target:
        raise ProjectError(409, "BUILD_TARGET_MISMATCH", build_id=build_id, build_target=build_rec["target"])
    if build_rec["status"] != "ready":
        # A failed build is never replaced silently by an older binary.
        raise ProjectError(409, "BUILD_NOT_READY", build_id=build_id, build_status=build_rec["status"],
                           failed_stage=build_rec.get("failed_stage"))
    return build_rec


@_guard
def run(project_id: str, target: str, build_id: str | None = None, publish_input: bool = True,
        queue_depth: int | None = None, _out_path: str | None = None) -> dict:
    _check_target(target)
    if publish_input:
        queue_depth = _valid_queue(queue_depth)
    elif queue_depth is not None:
        raise ProjectError(400, "QUEUE_DEPTH_WITHOUT_PUBLISH")
    if _out_path is not None and not OUT_RE.match(_out_path):
        raise ProjectError(400, "INVALID_OUT_PATH")
    build_rec = _pick_build(project_id, target, build_id)
    build_id = build_rec["build_id"]
    run_id = projects.new_run_id(project_id)
    folder = projects.project_dir(project_id)
    record = {
        "run_id": run_id, "project_id": project_id, "build_id": build_id, "target": target,
        "access_mode": "OBSERVE", "input_published": publish_input,
        "input": {"queue_depth": queue_depth}, "status": "running", "error_stage": None, "reason": None,
        "decision": {"target_speed_pct": None}, "write_ok": False, "exit_code": None, "app_output": None,
        "commands": [], "source_sha256": build_rec["source_sha256"], "binary_sha256": build_rec["binary_sha256"],
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }

    app_args = ["--run-id", run_id, "--build-id", build_id]
    if target == LIVE:
        if publish_input:
            step = _plink("publish_input", f"/tmp/lab_input {int(queue_depth)}")
            record["commands"].append(step)
            if not step["ok"]:
                return _finish(record, folder, observe.read_live_signals, "failed", "publish_input", "INPUT_PUBLISH_FAILED")
        remote = f"{build_rec['remote_path']} {' '.join(app_args)}" + (f" --out {_out_path}" if _out_path else "")
        step = _plink("run_app", remote)
    else:
        io = observe.mock_io_dir(folder)
        if publish_input:
            (io / "queue_depth.txt").write_text(f"{int(queue_depth)}\n", encoding="ascii")
            record["commands"].append({"stage": "publish_input", "argv": ["write", "mock_io/queue_depth.txt"],
                                       "exit_code": 0, "stdout": "", "stderr": "", "ok": True})
        argv = [str(folder / "builds" / build_id / ("conv1_app_mock.exe" if os.name == "nt" else "conv1_app_mock"))]
        argv += app_args + ["--in", str(io / "queue_depth.txt"), "--out", _out_path or str(io / "target_speed_pct.txt")]
        step = _exec("run_app", argv, timeout=30)
    record["commands"].append(step)
    record["exit_code"] = step["exit_code"]
    app = None
    for line in reversed(step["stdout"].strip().splitlines()):
        try:
            app = json.loads(line)
            break
        except ValueError:
            continue
    record["app_output"] = app
    reader = (lambda: observe.read_live_signals()) if target == LIVE else (lambda: observe.read_mock_signals(folder))
    if not isinstance(app, dict):
        return _finish(record, folder, reader, "failed", "run_app", "APP_OUTPUT_INVALID" if step["ok"] else "APP_START_FAILED")
    depth = app.get("input_queue_depth")
    if record["input"]["queue_depth"] is None and isinstance(depth, int) and not isinstance(depth, bool):
        record["input"]["queue_depth"] = depth  # what the app really read when this run published nothing
    record["write_ok"] = bool(app.get("write_ok"))
    record["decision"]["target_speed_pct"] = app.get("decision_target_speed_pct")
    if app.get("ok") is True and step["exit_code"] == 0:
        return _finish(record, folder, reader, "ok", None, None)
    return _finish(record, folder, reader, "failed", app.get("error_stage") or "run_app", app.get("reason") or "APP_FAILED")


def _finish(record: dict, folder: Path, reader, status: str, stage: str | None, reason: str | None) -> dict:
    observed = reader()
    speed = observed["target_speed_pct"]
    decision = record["decision"]["target_speed_pct"]
    record.update(status=status, error_stage=stage, reason=reason, observed=observed,
                  # A value in QPP only belongs to this run when this run wrote it and it matches the decision.
                  value_attributed_to_run=bool(record["write_ok"] and speed["state"] == "VALID" and speed["value"] == decision),
                  finished_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    projects.save_run(record["project_id"], record)
    return record
