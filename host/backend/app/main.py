"""QNX2Studio host API."""
from __future__ import annotations

from typing import Literal

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt

from . import observe, projects, runner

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
