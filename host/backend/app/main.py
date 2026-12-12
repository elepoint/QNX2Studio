"""QNX2Studio host API."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import projects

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
