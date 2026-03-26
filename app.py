import copy
import os
import threading
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from config import get_secret_key
from services import ProjectAgentService, ProjectRuntimeService, TrainingDataLogger

retrieve_context = None
index_project = None
try:
    from rag import index_project as _index_project
    from rag import retrieve_context as _retrieve_context

    index_project = _index_project
    retrieve_context = _retrieve_context
except Exception as e:
    print("RAG disabled at startup:", e)

    def index_project(*args, **kwargs):
        print("index_project() called but RAG is disabled.")

    def retrieve_context(*args, **kwargs):
        return ""


class CreateProjectRequest(BaseModel):
    project_name: str | None = None
    task: str
    client_request_id: str | None = None


class UpdateProjectRequest(BaseModel):
    modification: str
    client_request_id: str | None = None


app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")
app.state.secret_key = get_secret_key()

PROJECT_BASE = "project_output"
runtime_service = ProjectRuntimeService()
training_logger = TrainingDataLogger()


class OperationCancelled(Exception):
    pass


class CancelRegistry:
    def __init__(self):
        self._lock = threading.Lock()
        self._entries = {}

    def register(self, request_id, operation, project_folder):
        if not request_id:
            return
        with self._lock:
            self._entries[request_id] = {
                "event": threading.Event(),
                "operation": operation,
                "project_folder": project_folder,
            }

    def cancel(self, request_id):
        if not request_id:
            return None
        with self._lock:
            entry = self._entries.get(request_id)
            if entry:
                entry["event"].set()
            return entry

    def is_cancelled(self, request_id):
        if not request_id:
            return False
        with self._lock:
            entry = self._entries.get(request_id)
            return bool(entry and entry["event"].is_set())

    def clear(self, request_id):
        if not request_id:
            return
        with self._lock:
            self._entries.pop(request_id, None)


cancel_registry = CancelRegistry()


def get_agent_service():
    return ProjectAgentService()


def capture_trace(agent_service):
    return copy.deepcopy(agent_service.last_trace) if agent_service.last_trace else None


def safe_index_project(project_folder):
    try:
        index_project(project_folder)
    except Exception as exc:
        print(f"RAG indexing skipped: {exc}")


def build_context(project_folder, query):
    try:
        rag_context = retrieve_context(project_folder, query) or ""
    except Exception as exc:
        print(f"RAG retrieval skipped: {exc}")
        rag_context = ""
    snapshot = runtime_service.get_project_snapshot(project_folder)
    parts = []
    if rag_context:
        parts.append(f"Relevant retrieved context:\n{rag_context}")
    if snapshot:
        parts.append(f"Current project snapshot:\n{snapshot}")
    return "\n\n".join(parts)


def ensure_not_cancelled(request_id, operation, project_folder):
    if not cancel_registry.is_cancelled(request_id):
        return
    if operation == "create":
        runtime_service.delete_project(project_folder)
    raise OperationCancelled("Request was cancelled.")


def generate_and_repair_project(agent_service, user_task, project_name, project_folder, language_hint, request_id=None):
    traces = []
    runtime_service.write_project_metadata(project_folder, original_task=user_task)
    ensure_not_cancelled(request_id, "create", project_folder)
    project_payload = agent_service.generate_project(user_task, language_hint=language_hint)
    traces.append(capture_trace(agent_service))
    ensure_not_cancelled(request_id, "create", project_folder)
    runtime_service.save_files(project_payload, project_folder)
    safe_index_project(project_folder)
    ensure_not_cancelled(request_id, "create", project_folder)
    runtime_service.install_requirements(project_folder)
    ensure_not_cancelled(request_id, "create", project_folder)

    validation = runtime_service.validate_project(project_folder)
    auto_fixed = False
    if not validation["success"]:
        auto_fixed = True
        context = build_context(project_folder, user_task)
        fixed_payload = agent_service.fix_project(
            prompt=user_task,
            error=validation["error"],
            language_hint=language_hint,
            context=context,
        )
        traces.append(capture_trace(agent_service))
        project_payload = fixed_payload
        ensure_not_cancelled(request_id, "create", project_folder)
        runtime_service.save_files(project_payload, project_folder)
        safe_index_project(project_folder)
        ensure_not_cancelled(request_id, "create", project_folder)
        runtime_service.install_requirements(project_folder)
        ensure_not_cancelled(request_id, "create", project_folder)

        validation = runtime_service.validate_project(project_folder)
        if not validation["success"]:
            raise ValueError(f"The generated project still has code errors after auto-fix: {validation['error']}")

    training_logger.log_generation(
        project_name=project_name,
        user_task=user_task,
        language_hint=language_hint,
        auto_fixed=auto_fixed,
        validation_error=validation["error"],
        final_payload=project_payload,
        metadata=runtime_service.read_project_metadata(project_folder),
        traces=traces,
    )


def update_existing_project(agent_service, project_name, project_folder, modification, language_hint, request_id=None):
    traces = []
    update_prompt = runtime_service.build_update_prompt(project_folder, modification)
    context = build_context(project_folder, update_prompt)
    project_payload = agent_service.fix_project(
        prompt=update_prompt,
        language_hint=language_hint,
        context=context,
    )
    traces.append(capture_trace(agent_service))
    ensure_not_cancelled(request_id, "update", project_folder)
    runtime_service.save_files(project_payload, project_folder)
    safe_index_project(project_folder)
    ensure_not_cancelled(request_id, "update", project_folder)
    runtime_service.install_requirements(project_folder)
    ensure_not_cancelled(request_id, "update", project_folder)

    validation = runtime_service.validate_project(project_folder)
    auto_fixed = False
    if not validation["success"]:
        auto_fixed = True
        repair_query = f"{update_prompt}\n{validation['error']}"
        repair_context = build_context(project_folder, repair_query)
        fixed_payload = agent_service.fix_project(
            prompt=update_prompt,
            error=validation["error"],
            language_hint=language_hint,
            context=repair_context,
        )
        traces.append(capture_trace(agent_service))
        project_payload = fixed_payload
        ensure_not_cancelled(request_id, "update", project_folder)
        runtime_service.save_files(project_payload, project_folder)
        safe_index_project(project_folder)
        ensure_not_cancelled(request_id, "update", project_folder)
        runtime_service.install_requirements(project_folder)
        ensure_not_cancelled(request_id, "update", project_folder)

        validation = runtime_service.validate_project(project_folder)
        if not validation["success"]:
            raise ValueError(f"Project update could not be repaired automatically: {validation['error']}")

    runtime_service.write_project_metadata(project_folder, update_request=modification)
    training_logger.log_update(
        project_name=project_name,
        modification=modification,
        language_hint=language_hint,
        update_prompt=update_prompt,
        context=context,
        auto_fixed=auto_fixed,
        validation_error=validation["error"],
        final_payload=project_payload,
        metadata=runtime_service.read_project_metadata(project_folder),
        traces=traces,
    )


def get_project_state(project_name):
    project_folder = os.path.join(PROJECT_BASE, project_name)
    result = runtime_service.run_app(project_folder)
    if result["success"]:
        return {
            "project_name": project_name,
            "status": "success",
            "log": "Project started successfully. Use the link below to open it.",
            "project_url": result.get("url"),
            "metadata": runtime_service.read_project_metadata(project_folder),
        }

    return {
        "project_name": project_name,
        "status": "error",
        "log": f"Project created, but it could not be started automatically: {result['error']}",
        "project_url": None,
        "metadata": runtime_service.read_project_metadata(project_folder),
    }


def list_projects():
    base = Path(PROJECT_BASE)
    if not base.exists():
        return []

    projects = []
    for path in sorted([p for p in base.iterdir() if p.is_dir()], key=lambda item: item.name.lower()):
        metadata = runtime_service.read_project_metadata(str(path))
        projects.append(
            {
                "name": path.name,
                "original_task": metadata.get("original_task", ""),
                "updates": metadata.get("updates", []),
            }
        )
    return projects


def json_error(message, code=400):
    return JSONResponse(status_code=code, content={"ok": False, "message": message})


@app.get("/", response_class=HTMLResponse)
@app.get("/project/{project_name}", response_class=HTMLResponse)
async def index(request: Request, project_name: str | None = None):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"initial_project_name": project_name},
    )


@app.get("/api/projects")
async def api_projects():
    return {"ok": True, "projects": list_projects()}


@app.post("/api/requests/{request_id}/cancel")
async def api_cancel_request(request_id: str):
    entry = cancel_registry.cancel(request_id)
    if entry and entry.get("operation") == "create":
        runtime_service.delete_project(entry.get("project_folder"))
    return {"ok": True}


@app.post("/api/projects")
async def api_create_project(request: Request, payload: CreateProjectRequest):
    user_task = (payload.task or "").strip()
    project_name = (payload.project_name or "").strip() or "my_project"
    client_request_id = (payload.client_request_id or "").strip() or None
    if not user_task:
        return json_error("Project description is required.")

    project_folder = os.path.join(PROJECT_BASE, project_name)
    agent_service = get_agent_service()
    language_hint = agent_service.detect_language(user_task)
    cancel_registry.register(client_request_id, "create", project_folder)
    was_cancelled = False

    try:
        generate_and_repair_project(agent_service, user_task, project_name, project_folder, language_hint, request_id=client_request_id)
    except OperationCancelled:
        return JSONResponse(status_code=499, content={"ok": False, "message": "Request was cancelled."})
    except Exception as exc:
        error_message = ProjectAgentService.format_ai_error(exc)
        if await request.is_disconnected():
            return JSONResponse(status_code=499, content={"ok": False, "message": "Client closed request."})
        runtime_service.append_chat_history(
            project_folder,
            [
                {"role": "user", "text": user_task},
                {"role": "assistant", "text": f"I hit a problem while working on this request: {error_message}"},
            ],
        )
        training_logger.log_failure(
            project_name=project_name,
            operation="create",
            user_input=user_task,
            language_hint=language_hint,
            error=error_message,
            trace=capture_trace(agent_service),
        )
        return json_error(error_message, 500)
    finally:
        was_cancelled = cancel_registry.is_cancelled(client_request_id)
        cancel_registry.clear(client_request_id)

    if was_cancelled:
        runtime_service.delete_project(project_folder)
        return JSONResponse(status_code=499, content={"ok": False, "message": "Request was cancelled."})
    if await request.is_disconnected():
        return JSONResponse(status_code=499, content={"ok": False, "message": "Client closed request."})

    project_state = get_project_state(project_name)
    runtime_service.append_chat_history(
        project_folder,
        [
            {"role": "user", "text": user_task},
            {"role": "assistant", "text": build_completion_reply(project_state, False)},
        ],
    )
    project_state = get_project_state(project_name)

    return {
        "ok": True,
        "message": f"Project '{project_name}' created successfully.",
        "project": project_state,
        "projects": list_projects(),
    }


@app.get("/api/project/{project_name}")
async def api_project(project_name: str):
    project_folder = os.path.join(PROJECT_BASE, project_name)
    if not os.path.isdir(project_folder):
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"ok": True, "project": get_project_state(project_name)}


@app.post("/api/project/{project_name}/update")
async def api_update_project(request: Request, project_name: str, payload: UpdateProjectRequest):
    project_folder = os.path.join(PROJECT_BASE, project_name)
    if not os.path.isdir(project_folder):
        return json_error("Project not found.", 404)

    modification = (payload.modification or "").strip()
    client_request_id = (payload.client_request_id or "").strip() or None
    if not modification:
        return json_error("Update request is required.")

    cancel_registry.register(client_request_id, "update", project_folder)
    was_cancelled = False
    try:
        agent_service = get_agent_service()
        language_hint = agent_service.detect_language(modification)
        update_existing_project(agent_service, project_name, project_folder, modification, language_hint, request_id=client_request_id)
    except OperationCancelled:
        return JSONResponse(status_code=499, content={"ok": False, "message": "Request was cancelled."})
    except Exception as exc:
        error_message = ProjectAgentService.format_ai_error(exc)
        if await request.is_disconnected():
            return JSONResponse(status_code=499, content={"ok": False, "message": "Client closed request."})
        runtime_service.append_chat_history(
            project_folder,
            [
                {"role": "user", "text": modification},
                {"role": "assistant", "text": f"I hit a problem while working on this request: {error_message}"},
            ],
        )
        training_logger.log_failure(
            project_name=project_name,
            operation="update",
            user_input=modification,
            error=error_message,
            trace=capture_trace(agent_service),
        )
        return json_error(error_message, 500)
    finally:
        was_cancelled = cancel_registry.is_cancelled(client_request_id)
        cancel_registry.clear(client_request_id)

    if was_cancelled:
        return JSONResponse(status_code=499, content={"ok": False, "message": "Request was cancelled."})
    if await request.is_disconnected():
        return JSONResponse(status_code=499, content={"ok": False, "message": "Client closed request."})

    project_state = get_project_state(project_name)
    runtime_service.append_chat_history(
        project_folder,
        [
            {"role": "user", "text": modification},
            {"role": "assistant", "text": build_completion_reply(project_state, True)},
        ],
    )
    project_state = get_project_state(project_name)

    return {
        "ok": True,
        "message": "Project updated successfully.",
        "project": project_state,
        "projects": list_projects(),
    }


def build_completion_reply(project, is_update):
    lines = []
    lines.append("The update is complete." if is_update else f'The project "{project["project_name"]}" has been created.')
    lines.append(project.get("log") or "The operation finished.")
    if project.get("project_url"):
        lines.append(f'You can open it here: {project["project_url"]}')
    metadata = project.get("metadata") or {}
    if metadata.get("original_task"):
        lines.append(f'Current project goal: {metadata["original_task"]}')
    return " ".join(lines)


if __name__ == "__main__":
    os.makedirs(PROJECT_BASE, exist_ok=True)
    uvicorn.run("app:app", host="127.0.0.1", port=5000, reload=True)
