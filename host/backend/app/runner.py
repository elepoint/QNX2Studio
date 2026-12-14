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
REMOTE_APP_RE = re.compile(r"^/tmp/qnx2studio/[a-z0-9-]+/build-\d{3,}/conv1_app$")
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
        if windows:
            base = {k.upper(): v for k, v in os.environ.items()}
            parsed = {k.upper(): v for k, v in parsed.items()}
        else:
            base = dict(os.environ)
        _qnx_env = {**base, **parsed}
    return _qnx_env


def _which(name: str, env: dict | None = None) -> str:
    src = env or os.environ
    path = next((v for k, v in src.items() if k.upper() == "PATH"), None) if os.name == "nt" else src.get("PATH")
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
        try:
            probe = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=20, errors="replace")
        except FileNotFoundError:
            raise ProjectError(
                503,
                "PUTTY_NOT_FOUND",
                hint="Install PuTTY (plink.exe/pscp.exe) or set PUTTY_DIR.",
            ) from None
        except (subprocess.TimeoutExpired, OSError):
            raise ProjectError(
                503,
                "GUEST_UNREACHABLE",
                hint="Start the QNX 8.0 QEMU guest (scripts/run_qemu.ps1) and verify SSH on 127.0.0.1:2222.",
            ) from None
        match = re.search(r"SHA256:[A-Za-z0-9+/=]+", probe.stderr + probe.stdout)
        if probe.returncode == 0 or match:
            _hostkeys[key] = ["-hostkey", match.group(0)] if (probe.returncode != 0 and match) else []
        else:
            return base + tail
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
    projects.save_build(project_id, record, src["content"])
    if target == LIVE:
        try:
            env = qnx_env()
        except ProjectError as exc:
            record.update(status="compile_failed", failed_stage="compile", error_reason=exc.reason)
            projects.save_build(project_id, record, src["content"])
            raise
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
        steps: list[dict] = []
        stage = "deploy_mkdir"
        try:
            steps.append(_plink("deploy_mkdir", f"mkdir -p {remote_dir}"))
            if steps[-1]["ok"]:
                stage = "deploy_copy"
                steps.append(_pscp("deploy_copy", binary, remote))
            if steps[-1]["ok"]:
                stage = "deploy_chmod"
                steps.append(_plink("deploy_chmod", f"chmod +x {remote} && ls -l {remote}"))
            if steps[-1]["ok"]:
                stage = "deploy_verify"
                steps.append(_plink("deploy_verify", f"shasum -a 256 {remote}"))
        except ProjectError as exc:
            record["commands"].extend(steps)
            record.update(status="deploy_failed", failed_stage=stage, error_reason=exc.reason)
            projects.save_build(project_id, record, src["content"])
            raise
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


def _preflight_live(project_id: str, build_rec: dict, publish_input: bool) -> None:
    """Verify guest reachability, common QNX tools, deployed app binary, and services before publishing input."""
    remote_path = build_rec.get("remote_path") or ""
    if not REMOTE_APP_RE.match(remote_path):
        raise ProjectError(
            409,
            "GUEST_BINARY_MISSING",
            build_id=build_rec["build_id"],
            remote_path=remote_path or None,
            hint="Deployed app binary path is missing or invalid. Click Build & Deploy to compile and deploy it.",
        )
    cmd = (
        "echo PROBE_OK; "
        "[ -x /tmp/lab_input ] && echo TOOL_LAB_INPUT=1 || echo TOOL_LAB_INPUT=0; "
        "[ -x /tmp/qpp ] && echo TOOL_QPP=1 || echo TOOL_QPP=0; "
        "[ -x /tmp/qpp_adaptor ] && echo TOOL_ADAPTOR=1 || echo TOOL_ADAPTOR=0; "
        f"[ -x {remote_path} ] && echo APP_BIN=1 || echo APP_BIN=0; "
        "([ -d /dev/twin ] || sudo pidin -F '%n' 2>/dev/null | tr -d ' ' | grep -Eq '(^|/)qpp$') "
        "&& echo SVC_QPP=1 || echo SVC_QPP=0; "
        "(sudo pidin -F '%n' 2>/dev/null | tr -d ' ' | grep -Eq '(^|/)qpp_adaptor$' "
        "|| pidin -F '%n' 2>/dev/null | tr -d ' ' | grep -Eq '(^|/)qpp_adaptor$') "
        "&& echo SVC_ADAPTOR=1 || echo SVC_ADAPTOR=0"
    )
    try:
        probe = _plink("preflight", cmd, timeout=15)
    except ProjectError as exc:
        if exc.reason == "GUEST_UNREACHABLE":
            projects.invalidate_session_run(project_id, LIVE, "RECONNECTED_UNVERIFIED")
        raise
    out = probe.get("stdout") or ""
    if "PROBE_OK" not in out:
        projects.invalidate_session_run(project_id, LIVE, "RECONNECTED_UNVERIFIED")
        raise ProjectError(
            503,
            "GUEST_UNREACHABLE",
            hint="Start the QNX 8.0 QEMU guest (scripts/run_qemu.ps1) and verify SSH on 127.0.0.1:2222.",
        )
    flags = dict(re.findall(r"(TOOL_LAB_INPUT|TOOL_QPP|TOOL_ADAPTOR|APP_BIN|SVC_QPP|SVC_ADAPTOR)=([01])", out))
    missing_tools = []
    if publish_input and flags.get("TOOL_LAB_INPUT") != "1":
        missing_tools.append("/tmp/lab_input")
    if flags.get("TOOL_QPP") != "1":
        missing_tools.append("/tmp/qpp")
    if flags.get("TOOL_ADAPTOR") != "1":
        missing_tools.append("/tmp/qpp_adaptor")
    app_missing = flags.get("APP_BIN") != "1"
    if missing_tools:
        extra = " Then click Build & Deploy to redeploy your app binary." if app_missing else ""
        raise ProjectError(
            409,
            "GUEST_TOOLS_MISSING",
            missing_tools=missing_tools,
            app_binary_missing=app_missing,
            hint=f"Guest tools missing on QNX ({', '.join(missing_tools)}). "
                 f"Run scripts/guest_services.ps1 -Profile stop, scripts/deploy_qnx.ps1, and "
                 f"scripts/guest_services.ps1 -Profile lab.{extra}",
        )
    if app_missing:
        raise ProjectError(
            409,
            "GUEST_BINARY_MISSING",
            build_id=build_rec["build_id"],
            remote_path=remote_path,
            hint=f"Deployed app binary is missing on QNX ({remote_path}). "
                 f"Click Build & Deploy to compile and deploy it again.",
        )
    stopped = []
    if flags.get("SVC_QPP") != "1":
        stopped.append("qpp")
    if flags.get("SVC_ADAPTOR") != "1":
        stopped.append("qpp_adaptor")
    if stopped:
        projects.invalidate_session_run(project_id, LIVE, "RECONNECTED_UNVERIFIED")
        raise ProjectError(
            503,
            "GUEST_SERVICES_STOPPED",
            stopped_services=stopped,
            hint=f"Required QNX guest services are not running ({', '.join(stopped)}). "
                 f"Start them with scripts/guest_services.ps1 -Profile lab.",
        )


def _is_valid_app_record(obj, run_id: str, build_id: str, exit_code: int) -> bool:
    if not isinstance(obj, dict):
        return False
    if obj.get("run_id") != run_id or obj.get("build_id") != build_id:
        return False
    ok = obj.get("ok")
    write_ok = obj.get("write_ok")
    if not isinstance(ok, bool) or not isinstance(write_ok, bool):
        return False
    if ok is True:
        if exit_code != 0 or write_ok is not True:
            return False
        q = obj.get("input_queue_depth")
        d = obj.get("decision_target_speed_pct")
        if isinstance(q, bool) or not isinstance(q, int) or not 0 <= q <= 20:
            return False
        if isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 100:
            return False
        if not isinstance(obj.get("observed_target_speed_pct"), str):
            return False
        return True
    if exit_code == 0 or write_ok is not False:
        return False
    if not isinstance(obj.get("error_stage"), str) or not obj["error_stage"]:
        return False
    if not isinstance(obj.get("reason"), str) or not obj["reason"]:
        return False
    if "input_queue_depth" in obj:
        q = obj["input_queue_depth"]
        if isinstance(q, bool) or not isinstance(q, int):
            return False
    if "decision_target_speed_pct" in obj:
        d = obj["decision_target_speed_pct"]
        if isinstance(d, bool) or not isinstance(d, int):
            return False
    return True


def _extract_app_output(stdout: str, run_id: str, build_id: str, exit_code: int) -> dict | None:
    decoder = json.JSONDecoder()
    for line in reversed(stdout.splitlines()):
        stripped = line.rstrip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
            if _is_valid_app_record(parsed, run_id, build_id, exit_code):
                return parsed
        except ValueError:
            pass
        if stripped.endswith("}"):
            pos = stripped.rfind("{")
            while pos != -1:
                try:
                    parsed, end = decoder.raw_decode(stripped, pos)
                    if end == len(stripped) and _is_valid_app_record(parsed, run_id, build_id, exit_code):
                        return parsed
                except ValueError:
                    pass
                pos = stripped.rfind("{", 0, pos)
    return None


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
    if target == LIVE:
        _preflight_live(project_id, build_rec, publish_input)
    build_id = build_rec["build_id"]
    run_id = projects.new_run_id(project_id)
    folder = projects.project_dir(project_id)
    record = {
        "run_id": run_id, "project_id": project_id, "build_id": build_id, "target": target,
        "access_mode": "OBSERVE", "input_published": False,
        "input": {
            "queue_depth": queue_depth,
            "requested_queue_depth": queue_depth if publish_input else None,
            "app_queue_depth": None,
            "input_match": None,
        },
        "status": "running", "error_stage": None, "reason": None,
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
                record["exit_code"] = step["exit_code"]
                return _finish(record, folder, observe.read_live_signals, "failed", "publish_input", "INPUT_PUBLISH_FAILED")
            record["input_published"] = True
        remote = f"{build_rec['remote_path']} {' '.join(app_args)}" + (f" --out {_out_path}" if _out_path else "")
        step = _plink("run_app", remote)
    else:
        io = observe.mock_io_dir(folder)
        if publish_input:
            (io / "queue_depth.txt").write_text(f"{int(queue_depth)}\n", encoding="ascii")
            record["commands"].append({"stage": "publish_input", "argv": ["write", "mock_io/queue_depth.txt"],
                                       "exit_code": 0, "stdout": "", "stderr": "", "ok": True})
            record["input_published"] = True
        argv = [str(folder / "builds" / build_id / ("conv1_app_mock.exe" if os.name == "nt" else "conv1_app_mock"))]
        argv += app_args + ["--in", str(io / "queue_depth.txt"), "--out", _out_path or str(io / "target_speed_pct.txt")]
        step = _exec("run_app", argv, timeout=30)
    record["commands"].append(step)
    record["exit_code"] = step["exit_code"]
    app = _extract_app_output(step["stdout"], run_id, build_id, step["exit_code"])
    record["app_output"] = app
    reader = (lambda: observe.read_live_signals()) if target == LIVE else (lambda: observe.read_mock_signals(folder))
    if not isinstance(app, dict):
        not_started = (not step["ok"]) and (step["exit_code"] in (-1, 64, 126, 127)) and not step["stdout"].strip()
        if not_started:
            record["write_ok"] = False
            return _finish(record, folder, reader, "failed", "run_app", "APP_START_FAILED")
        record["write_ok"] = None
        return _finish(record, folder, reader, "failed", "run_app", "APP_OUTPUT_INVALID")
    depth = app.get("input_queue_depth")
    if isinstance(depth, int) and not isinstance(depth, bool):
        record["input"]["app_queue_depth"] = depth
        record["input"]["queue_depth"] = depth
        req_q = record["input"]["requested_queue_depth"]
        if req_q is not None:
            record["input"]["input_match"] = (depth == req_q)
    record["write_ok"] = bool(app.get("write_ok"))
    record["decision"]["target_speed_pct"] = app.get("decision_target_speed_pct")
    if app.get("ok") is True and step["exit_code"] == 0:
        if record["input"]["input_match"] is False:
            return _finish(record, folder, reader, "failed", "input_read", "INPUT_MISMATCH")
        return _finish(record, folder, reader, "ok", None, None)
    return _finish(record, folder, reader, "failed", app.get("error_stage") or "run_app", app.get("reason") or "APP_FAILED")


def _finish(record: dict, folder: Path, reader, status: str, stage: str | None, reason: str | None) -> dict:
    observed = reader()
    q_obs = observed["queue_depth"]
    speed = observed["target_speed_pct"]
    decision = record["decision"]["target_speed_pct"]
    app_q = record["input"].get("app_queue_depth")
    input_ok = (record["input"].get("input_match") is not False) and (
        app_q is not None and q_obs["state"] == "VALID" and q_obs["value"] == app_q
    )
    record.update(
        status=status,
        error_stage=stage,
        reason=reason,
        observed=observed,
        # A value in QPP only belongs to this run when it succeeded, wrote it, and inputs/outputs match.
        value_attributed_to_run=bool(
            status == "ok" and record["write_ok"] is True and input_ok and speed["state"] == "VALID" and speed["value"] == decision
        ),
        finished_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    )
    projects.save_run(record["project_id"], record)
    return record
