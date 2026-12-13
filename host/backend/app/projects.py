"""Physical project storage: one directory per project under the runtime root.

Layout of <runtime>/projects/<project_id>/:
    project.json, src/control.c, src/main.c, Makefile, lab_catalog.json,
    builds/<build_id>/{meta.json,control.c}, runs/<run_id>.json
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from threading import RLock

ROOT = Path(__file__).resolve().parents[3]
TEMPLATES_DIR = ROOT / "templates"
ASSETS_DIR = ROOT / "assets"
TEMPLATE_ID = "conveyor_conv1"
EDITABLE_FILE = "src/control.c"
READABLE_FILES = ("src/control.c", "src/main.c", "Makefile", "lab_catalog.json")
STARTER_MARKER = "QNX2STUDIO_STARTER_TODO"
MAX_SOURCE_BYTES = 64 * 1024
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
lock = RLock()
# In-memory registry of the latest attributed run in this backend session.
# Keyed globally for shared LIVE_QNX and per-project for isolated MOCK_QNX.
_session_runs: dict[tuple[str, str | None], dict] = {}


def session_key(project_id: str, target: str) -> tuple[str, str | None]:
    return ("LIVE_QNX", None) if target == "LIVE_QNX" else (target, project_id)


def get_session_run(project_id: str, target: str) -> dict | None:
    with lock:
        rec = _session_runs.get(session_key(project_id, target))
        return dict(rec) if rec else None


def invalidate_session_run(project_id: str, target: str, reason: str,
                           expected_run: tuple[str, str] | None = None) -> None:
    with lock:
        rec = _session_runs.get(session_key(project_id, target))
        if rec is None:
            return
        if expected_run is not None and (rec["project_id"], rec["run_id"]) != expected_run:
            return
        rec["invalidated"] = True
        rec["invalidate_reason"] = reason


class ProjectError(Exception):
    def __init__(self, status: int, reason: str, **extra):
        super().__init__(reason)
        self.status, self.reason, self.extra = status, reason, extra


def runtime_dir() -> Path:
    return Path(os.environ.get("QNX2STUDIO_RUNTIME_DIR") or ROOT / ".runtime")


def projects_dir() -> Path:
    return runtime_dir() / "projects"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _write_json(path: Path, data: dict) -> None:
    _atomic_write(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


def project_dir(project_id: str) -> Path:
    """Resolve a project directory; reject anything that is not a plain stored ID."""
    if not isinstance(project_id, str) or not ID_RE.match(project_id):
        raise ProjectError(400, "INVALID_PROJECT_ID")
    path = projects_dir() / project_id
    if not (path / "project.json").is_file():
        raise ProjectError(404, "UNKNOWN_PROJECT")
    return path


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return slug or "project"


def list_templates() -> list[dict]:
    meta = json.loads((TEMPLATES_DIR / TEMPLATE_ID / "template.json").read_text(encoding="utf-8"))
    example = (TEMPLATES_DIR / TEMPLATE_ID / "control_example_a.c").read_text(encoding="utf-8")
    return [{**meta, "example_source": example}]


def create_project(display_name: str, template_id: str = TEMPLATE_ID) -> dict:
    name = (display_name or "").strip()
    if not 1 <= len(name) <= 80 or any(ord(c) < 32 for c in name):
        raise ProjectError(400, "INVALID_DISPLAY_NAME")
    if template_id != TEMPLATE_ID:
        raise ProjectError(404, "UNKNOWN_TEMPLATE")
    with lock:
        # The random suffix keeps equal display names in separate directories.
        project_id = f"{_slug(name)}-{os.urandom(4).hex()}"
        root = projects_dir() / project_id
        template = TEMPLATES_DIR / template_id
        for rel, src in (("src/control.c", "control.c"), ("src/main.c", "main.c"),
                         ("Makefile", "Makefile"), ("lab_catalog.json", "lab_catalog.json")):
            _atomic_write(root / rel, (template / src).read_text(encoding="utf-8"))
        drawing = ASSETS_DIR / "drawings" / "workcell.dxf"
        if drawing.is_file():
            (root / "assets").mkdir(exist_ok=True)
            shutil.copyfile(drawing, root / "assets" / "workcell.dxf")
        project = {
            "project_id": project_id, "display_name": name, "template_id": template_id,
            "template_version": json.loads((template / "template.json").read_text(encoding="utf-8"))["version"],
            "created_at": _now(), "updated_at": _now(), "tutor_consent": False,
        }
        _write_json(root / "project.json", project)
    return get_project(project_id)


def _load_meta(root: Path) -> dict:
    return json.loads((root / "project.json").read_text(encoding="utf-8"))


def list_projects() -> list[dict]:
    base = projects_dir()
    rows = []
    if base.is_dir():
        for child in sorted(base.iterdir()):
            if (child / "project.json").is_file():
                rows.append(_load_meta(child))
    return sorted(rows, key=lambda p: p["updated_at"], reverse=True)


def get_project(project_id: str) -> dict:
    root = project_dir(project_id)
    meta = _load_meta(root)
    source = read_source(project_id)
    return {
        **meta, "files": list(READABLE_FILES), "editable_file": EDITABLE_FILE,
        "source": {k: source[k] for k in ("sha256", "is_starter_todo", "rel_path")},
        "builds": list_builds(project_id), "runs": list_runs(project_id),
        "has_drawing": (root / "assets" / "workcell.dxf").is_file(),
    }


def update_meta(project_id: str, **changes) -> dict:
    with lock:
        root = project_dir(project_id)
        meta = _load_meta(root)
        meta.update(changes, updated_at=_now())
        _write_json(root / "project.json", meta)
        return meta


def _file_path(project_id: str, rel: str) -> Path:
    if rel not in READABLE_FILES:
        raise ProjectError(403, "FILE_NOT_ALLOWED")
    return project_dir(project_id) / rel


def read_source(project_id: str, rel: str = EDITABLE_FILE) -> dict:
    path = _file_path(project_id, rel)
    text = path.read_text(encoding="utf-8")
    return {
        "rel_path": rel, "content": text, "sha256": sha256_text(text),
        "is_starter_todo": STARTER_MARKER in text, "writable": rel == EDITABLE_FILE,
    }


def save_source(project_id: str, content: str, expected_sha256: str | None, force: bool = False) -> dict:
    if not isinstance(content, str) or "\x00" in content or len(content.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ProjectError(400, "INVALID_SOURCE")
    with lock:
        path = _file_path(project_id, EDITABLE_FILE)
        disk = path.read_text(encoding="utf-8")
        disk_sha = sha256_text(disk)
        if not force:
            if expected_sha256 is None:
                raise ProjectError(400, "EXPECTED_SHA256_REQUIRED")
            if expected_sha256 != disk_sha:
                # An editor outside the workbench changed the file; keep it untouched.
                raise ProjectError(409, "EXTERNAL_EDIT_CONFLICT", disk_sha256=disk_sha, disk_content=disk)
        _atomic_write(path, content)
        update_meta(project_id)
    return read_source(project_id)


# ---- builds and runs -------------------------------------------------------

def _next_id(directory: Path, prefix: str, suffix: str = "") -> str:
    count = len(list(directory.iterdir())) if directory.is_dir() else 0
    return f"{prefix}-{count + 1:03d}"


def new_build_id(project_id: str) -> str:
    return _next_id(project_dir(project_id) / "builds", "build")


def new_run_id(project_id: str) -> str:
    return _next_id(project_dir(project_id) / "runs", "run")


def save_build(project_id: str, record: dict, source_snapshot: str) -> None:
    folder = project_dir(project_id) / "builds" / record["build_id"]
    _atomic_write(folder / "control.c", source_snapshot)
    _write_json(folder / "meta.json", record)
    update_meta(project_id, latest_build_id=record["build_id"])


def list_builds(project_id: str) -> list[dict]:
    base = project_dir(project_id) / "builds"
    rows = [json.loads((d / "meta.json").read_text(encoding="utf-8")) for d in sorted(base.glob("build-*"))
            if (d / "meta.json").is_file()] if base.is_dir() else []
    return rows


def get_build(project_id: str, build_id: str) -> dict:
    if not isinstance(build_id, str) or not re.match(r"^build-\d{3,}$", build_id):
        raise ProjectError(400, "INVALID_BUILD_ID")
    folder = project_dir(project_id) / "builds" / build_id
    if not (folder / "meta.json").is_file():
        raise ProjectError(404, "UNKNOWN_BUILD")
    return {**json.loads((folder / "meta.json").read_text(encoding="utf-8")),
            "source_snapshot": (folder / "control.c").read_text(encoding="utf-8")}


def save_run(project_id: str, record: dict) -> None:
    _write_json(project_dir(project_id) / "runs" / f"{record['run_id']}.json", record)
    update_meta(project_id)
    target = record.get("target")
    if target in ("LIVE_QNX", "MOCK_QNX"):
        key = session_key(project_id, target)
        inp = record.get("input") or {}
        with lock:
            if record.get("status") == "ok" and record.get("value_attributed_to_run") and inp.get("input_match") is not False:
                app_q = inp["app_queue_depth"] if "app_queue_depth" in inp else inp.get("queue_depth")
                _session_runs[key] = {
                    "project_id": project_id,
                    "run_id": record["run_id"],
                    "build_id": record["build_id"],
                    "queue_depth": app_q,
                    "target_speed_pct": (record.get("decision") or {}).get("target_speed_pct"),
                    "input_published": record.get("input_published"),
                    "invalidated": False,
                    "invalidate_reason": None,
                }
            else:
                _session_runs.pop(key, None)


def list_runs(project_id: str) -> list[dict]:
    base = project_dir(project_id) / "runs"
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(base.glob("run-*.json"))] if base.is_dir() else []


def get_run(project_id: str, run_id: str) -> dict:
    if not isinstance(run_id, str) or not re.match(r"^run-\d{3,}$", run_id):
        raise ProjectError(400, "INVALID_RUN_ID")
    path = project_dir(project_id) / "runs" / f"{run_id}.json"
    if not path.is_file():
        raise ProjectError(404, "UNKNOWN_RUN")
    return json.loads(path.read_text(encoding="utf-8"))


# ---- tutor threads (one file per target, so LIVE_QNX and MOCK_QNX never mix) --------------

def _thread_path(project_id: str, target: str) -> Path:
    if target not in ("LIVE_QNX", "MOCK_QNX"):
        raise ProjectError(400, "INVALID_TARGET")
    return project_dir(project_id) / "tutor_threads" / f"{target}.json"


def read_thread(project_id: str, target: str) -> list[dict]:
    path = _thread_path(project_id, target)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def append_thread(project_id: str, target: str, messages: list[dict]) -> None:
    with lock:
        path = _thread_path(project_id, target)
        _write_json_list(path, read_thread(project_id, target) + messages)


def _write_json_list(path: Path, rows: list) -> None:
    _atomic_write(path, json.dumps(rows, indent=2) + "\n")
