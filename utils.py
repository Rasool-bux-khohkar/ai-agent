import json

from services import ProjectAgentService, ProjectRuntimeService


_agent_service = None
_runtime_service = ProjectRuntimeService()


def _get_agent_service():
    global _agent_service
    if _agent_service is None:
        _agent_service = ProjectAgentService()
    return _agent_service


def generate_project(prompt):
    service = _get_agent_service()
    language_hint = service.detect_language(prompt)
    payload = service.generate_project(prompt, language_hint=language_hint)
    return json.dumps(payload)


def fix_project(prompt, error):
    service = _get_agent_service()
    language_hint = service.detect_language(prompt)
    payload = service.fix_project(prompt, error=error, language_hint=language_hint)
    return json.dumps(payload)


def clean_json(response_text):
    payload = _get_agent_service().clean_project_response(response_text)
    return json.dumps(payload)


def format_ai_error(exc):
    return ProjectAgentService.format_ai_error(exc)


def detect_language(user_input):
    return ProjectAgentService.detect_language(user_input)


def save_files(project_json, project_name="project"):
    if isinstance(project_json, str):
        payload = json.loads(project_json)
    else:
        payload = project_json
    _runtime_service.save_files(payload, project_name)


def run_app(project_path):
    return _runtime_service.run_app(project_path)


def install_requirements(project_path):
    _runtime_service.install_requirements(project_path)


def validate_project(project_path):
    return _runtime_service.validate_project(project_path)


def read_project_metadata(project_path):
    return _runtime_service.read_project_metadata(project_path)


def write_project_metadata(project_path, original_task=None, update_request=None):
    _runtime_service.write_project_metadata(project_path, original_task=original_task, update_request=update_request)


def get_project_snapshot(project_path, max_chars=14000):
    return _runtime_service.get_project_snapshot(project_path, max_chars=max_chars)
