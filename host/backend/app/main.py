"""QNX2Studio host API."""
from __future__ import annotations

from typing import Literal

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt

from . import cad_dxf, explain, observe, projects, runner, secrets_store, tutor

app = FastAPI(title="QNX2Studio", version="0.1.0")


@app.exception_handler(projects.ProjectError)
async def project_error_handler(_request, exc: projects.ProjectError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"ok": False, "reason": exc.reason, **exc.extra})


class CreateProject(BaseModel):
    display_name: str = Field(max_length=200)
    template_id: str = projects.TEMPLATE_ID


class SaveSource(BaseModel):
    content: str
    expected_sha256: str | None = None
    force: bool = False


class BuildRequest(BaseModel):
    target: str


class RunRequest(BaseModel):
    target: str
    build_id: str | None = None
    publish_input: StrictBool = True
    queue_depth: StrictInt | None = None


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "app": "QNX2Studio"}


@app.get("/api/templates")
def templates() -> list[dict]:
    return projects.list_templates()


@app.get("/api/projects")
def list_projects() -> list[dict]:
    return projects.list_projects()


@app.post("/api/projects")
def create_project(req: CreateProject) -> dict:
    return projects.create_project(req.display_name, req.template_id)


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> dict:
    return projects.get_project(project_id)


@app.get("/api/projects/{project_id}/source")
def get_source(project_id: str, file: str = projects.EDITABLE_FILE) -> dict:
    return projects.read_source(project_id, file)


@app.put("/api/projects/{project_id}/source")
def put_source(project_id: str, req: SaveSource) -> dict:
    return projects.save_source(project_id, req.content, req.expected_sha256, req.force)


@app.post("/api/projects/{project_id}/build")
def build(project_id: str, req: BuildRequest) -> dict:
    return runner.build(project_id, req.target)


@app.post("/api/projects/{project_id}/run")
def run(project_id: str, req: RunRequest) -> dict:
    return runner.run(project_id, req.target, req.build_id, req.publish_input, req.queue_depth)


@app.get("/api/projects/{project_id}/builds")
def builds(project_id: str) -> list[dict]:
    return projects.list_builds(project_id)


@app.get("/api/projects/{project_id}/runs")
def runs(project_id: str) -> list[dict]:
    return projects.list_runs(project_id)


# ---- observation (read only) --------------------------------------------------------

@app.get("/api/mode")
def mode() -> dict:
    return {"host_mode": observe.host_mode(), "live_target_mode": observe.target_access_mode()}


@app.get("/api/observe/conv1")
def observe_conv1(project_id: str, target: str = observe.LIVE) -> dict:
    return observe.observe_conv1(project_id, target)


# ---- demo CONTROL path (isolated regression, V13) ------------------------------------
# Every route below runs write_guard first, so OBSERVE hosts and mode mismatches are
# refused before the request body is read and before anything reaches the target.

def write_guard() -> None:
    observe.check_write_allowed()


DEVICE_PATH = r"^/dev/twin(/[A-Za-z0-9_]+){1,5}$"


class ControlRequest(BaseModel):
    device_path: str = Field(pattern=DEVICE_PATH)
    value: Literal["RUN", "STOP"]
    expect_blocked: StrictBool = False


class FaultRequest(BaseModel):
    action: Literal["BREACH", "RESET"]


class StressRequest(BaseModel):
    enabled: StrictBool


def _forward(endpoint: str, payload: dict) -> JSONResponse:
    try:
        status, body = observe.adaptor_post(endpoint, payload)
    except observe.httpx.HTTPError:
        return JSONResponse(status_code=503, content={"ok": False, "reason": "TARGET_UNAVAILABLE"})
    return JSONResponse(status_code=status, content=body)


@app.post("/api/control", dependencies=[Depends(write_guard)])
def control(req: ControlRequest) -> JSONResponse:
    payload = {"path": req.device_path, "value": req.value}
    if req.expect_blocked:
        payload["expect_blocked"] = True
    return _forward("control", payload)


@app.post("/api/fault", dependencies=[Depends(write_guard)])
def fault(req: FaultRequest) -> JSONResponse:
    return _forward("fault", {"action": req.action})


@app.post("/api/stress", dependencies=[Depends(write_guard)])
def stress(req: StressRequest) -> JSONResponse:
    return _forward("stress", {"enabled": req.enabled})


@app.get("/api/demo/status")
def demo_status() -> JSONResponse:
    """Controller status is only queried in CONTROL mode; OBSERVE never asks for it."""
    if observe.host_mode() != observe.CONTROL:
        raise projects.ProjectError(409, "CONTROLLER_STATUS_NOT_QUERIED_IN_OBSERVE", host_mode=observe.OBSERVE)
    try:
        return JSONResponse(content=observe.adaptor_get("status"))
    except observe.httpx.HTTPStatusError as exc:
        return JSONResponse(status_code=exc.response.status_code, content={"ok": False, "reason": "STATUS_UNAVAILABLE"})
    except (observe.httpx.HTTPError, ValueError):
        return JSONResponse(status_code=503, content={"ok": False, "reason": "TARGET_UNAVAILABLE"})


# ---- drawing, explanation, comparison -----------------------------------------------

@app.get("/api/projects/{project_id}/drawing")
def drawing(project_id: str) -> dict:
    root = projects.project_dir(project_id)
    path = root / "assets" / "workcell.dxf"
    if not path.is_file():
        path = projects.ASSETS_DIR / "drawings" / "workcell.dxf"  # projects made before the drawing existed
    parsed = cad_dxf.parse_dxf(path)
    labels = {row["cad_label"]: row for row in parsed["labels"]}
    bound = [("device", "Conv1", "Conv1", None),
             ("input", "QueueDepth", "QueueDepth", observe.QUEUE_PATH),
             ("output", "TargetSpeedPct", "TargetSpeedPct", observe.SPEED_PATH)]
    # Only exact labels are bound; a missing label is reported, never replaced by another one.
    binding = [{"role": role, "label": label, "path": sig_path, "found": name in labels,
                "x": labels[name]["x"] if name in labels else None,
                "y": labels[name]["y"] if name in labels else None} for role, label, name, sig_path in bound]
    return {**parsed, "binding": binding, "source_file": "assets/workcell.dxf"}


@app.get("/api/projects/{project_id}/explain")
def explain_run(project_id: str, target: str = observe.LIVE, run_id: str | None = None) -> dict:
    return explain.explain(project_id, target, run_id)


@app.get("/api/projects/{project_id}/compare")
def compare_runs(project_id: str, run_a: str, run_b: str) -> dict:
    return explain.compare(project_id, run_a, run_b)


# ---- tutor (read only) and local keys ----------------------------------------------------

class KeyRequest(BaseModel):
    provider: str
    key: str


class ConsentRequest(BaseModel):
    enabled: StrictBool


class ChatRequest(BaseModel):
    provider: str
    model: str | None = None
    target: str
    run_id: str | None = None
    question: str = Field(max_length=4000)


def loopback(request: Request) -> None:
    secrets_store.require_loopback(request)


@app.get("/api/secrets/tutor", dependencies=[Depends(loopback)])
def tutor_keys() -> dict:
    return secrets_store.status()


@app.put("/api/secrets/tutor", dependencies=[Depends(loopback)])
def tutor_save_key(req: KeyRequest) -> dict:
    secrets_store.save_key(req.provider, req.key)
    return secrets_store.status()


@app.delete("/api/secrets/tutor/{provider}", dependencies=[Depends(loopback)])
def tutor_delete_key(provider: str) -> dict:
    secrets_store.delete_key(provider)
    return secrets_store.status()


@app.put("/api/projects/{project_id}/tutor/consent")
def tutor_consent(project_id: str, req: ConsentRequest) -> dict:
    meta = projects.update_meta(project_id, tutor_consent=req.enabled)
    return {"project_id": project_id, "tutor_consent": meta["tutor_consent"]}


@app.get("/api/projects/{project_id}/tutor/thread")
def tutor_thread(project_id: str, target: str) -> dict:
    return tutor.thread(project_id, target)


@app.get("/api/projects/{project_id}/tutor/context")
def tutor_context(project_id: str, target: str, run_id: str | None = None) -> dict:
    """What would be sent, without sending anything."""
    _context, summary = tutor.build_context(project_id, target, run_id)
    return summary


@app.post("/api/projects/{project_id}/tutor/chat")
def tutor_chat(project_id: str, req: ChatRequest) -> dict:
    return tutor.chat(project_id, req.provider, req.model, req.target, req.run_id, req.question)
