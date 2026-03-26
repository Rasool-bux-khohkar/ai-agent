import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path


class ProjectRuntimeService:
    METADATA_FILE = ".ai_agent_project.json"
    IGNORED_DIRS = {"__pycache__", ".git", ".venv", "venv", "node_modules", "instance"}
    IGNORED_FILES = {METADATA_FILE}
    HOST = "127.0.0.1"
    PYTHON_PORT_START = 5001
    PHP_PORT_START = 8001
    NODE_PORT_START = 3001
    PORT_SEARCH_LIMIT = 200

    def __init__(self):
        self._running_projects = {}

    def save_files(self, project_payload, project_folder):
        files = project_payload.get("files", [])
        for file in files:
            filepath = os.path.join(project_folder, file["filename"])
            content = file["content"]

            directory = os.path.dirname(filepath)
            if directory:
                os.makedirs(directory, exist_ok=True)

            with open(filepath, "w", encoding="utf-8") as handle:
                handle.write(content)

    def install_requirements(self, project_folder):
        req_path = os.path.join(project_folder, "requirements.txt")
        if os.path.exists(req_path):
            subprocess.run([sys.executable, "-m", "pip", "install", "-r", req_path], check=False)

        package_json = os.path.join(project_folder, "package.json")
        node_modules = os.path.join(project_folder, "node_modules")
        if os.path.exists(package_json) and not os.path.exists(node_modules):
            subprocess.run("npm install", cwd=project_folder, check=False, shell=True)

    def validate_project(self, project_folder):
        app_path = os.path.abspath(os.path.join(project_folder, "app.py"))
        if os.path.exists(app_path):
            result = subprocess.run(
                ["python", "-m", "py_compile", app_path],
                cwd=project_folder,
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                return {"success": False, "error": (result.stderr or result.stdout).strip()}
        return {"success": True, "error": ""}

    def run_app(self, project_folder):
        try:
            cached = self._running_projects.get(project_folder)
            if cached and cached["process"].poll() is None:
                return {"success": True, "url": cached["url"]}

            if os.path.exists(os.path.join(project_folder, "app.py")):
                return self._run_python_app(project_folder)

            if os.path.exists(os.path.join(project_folder, "artisan")):
                port = self._find_available_port(self.PHP_PORT_START)
                url = f"http://{self.HOST}:{port}"
                process = self._spawn_process(
                    ["php", "artisan", "serve", "--host", self.HOST, "--port", str(port)],
                    project_folder,
                )
                return self._finalize_start(project_folder, process, url, port, startup_timeout=12)

            if os.path.exists(os.path.join(project_folder, "package.json")):
                port = self._find_available_port(self.NODE_PORT_START)
                url = f"http://localhost:{port}"
                env = self._build_runtime_env(port)
                process = self._spawn_process(["cmd", "/c", "npm", "start"], project_folder, env=env)
                return self._finalize_start(project_folder, process, url, port, startup_timeout=25)

            return {"success": False, "error": "Unknown project type"}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def stop_project(self, project_folder):
        cached = self._running_projects.pop(project_folder, None)
        if not cached:
            return

        process = cached.get("process")
        if not process or process.poll() is not None:
            return

        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()

    def delete_project(self, project_folder):
        self.stop_project(project_folder)
        if os.path.isdir(project_folder):
            shutil.rmtree(project_folder, ignore_errors=True)

    def _run_python_app(self, project_folder):
        app_path = os.path.join(project_folder, "app.py")
        app_text = Path(app_path).read_text(encoding="utf-8", errors="ignore")
        runtime = self._detect_python_runtime(app_text)
        port = self._find_available_port(self.PYTHON_PORT_START)
        url = f"http://{self.HOST}:{port}"
        env = self._build_runtime_env(port)

        if runtime == "flask-socketio":
            command = [
                sys.executable,
                "-c",
                (
                    "import os; "
                    "from app import app, socketio; "
                    "socketio.run("
                    "app, "
                    "host=os.environ.get('HOST', '127.0.0.1'), "
                    "port=int(os.environ.get('PORT', '5000')), "
                    "debug=False)"
                ),
            ]
        elif runtime == "flask":
            command = [
                sys.executable,
                "-m",
                "flask",
                "--app",
                "app.py",
                "run",
                "--host",
                self.HOST,
                "--port",
                str(port),
                "--no-debugger",
                "--no-reload",
            ]
        elif runtime == "fastapi":
            command = [sys.executable, "-m", "uvicorn", "app:app", "--host", self.HOST, "--port", str(port)]
        else:
            command = [sys.executable, "app.py"]

        process = self._spawn_process(command, project_folder, env=env)
        return self._finalize_start(project_folder, process, url, port, startup_timeout=15)

    def _detect_python_runtime(self, app_text):
        lowered = app_text.lower()
        if "flask_socketio" in lowered or "socketio(" in lowered:
            return "flask-socketio"
        if "from flask import" in lowered or "flask(" in lowered:
            return "flask"
        if "from fastapi import" in lowered or "fastapi(" in lowered:
            return "fastapi"
        return "generic"

    def _build_runtime_env(self, port):
        env = os.environ.copy()
        port_value = str(port)
        env["PORT"] = port_value
        env["APP_PORT"] = port_value
        env["HOST"] = self.HOST
        env["FLASK_RUN_HOST"] = self.HOST
        env["FLASK_RUN_PORT"] = port_value
        env["BROWSER"] = "none"
        return env

    def _spawn_process(self, command, project_folder, env=None):
        creationflags = 0
        for flag_name in ("CREATE_NEW_PROCESS_GROUP", "DETACHED_PROCESS", "CREATE_NO_WINDOW"):
            creationflags |= getattr(subprocess, flag_name, 0)

        log_path = self._runtime_log_path(project_folder)
        log_handle = open(log_path, "a", encoding="utf-8")

        process = subprocess.Popen(
            command,
            cwd=project_folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=log_handle,
            creationflags=creationflags,
        )
        log_handle.close()
        return process

    def _finalize_start(self, project_folder, process, url, port, startup_timeout):
        if self._wait_for_port(port, timeout=startup_timeout):
            self._running_projects[project_folder] = {"process": process, "url": url, "port": port}
            return {"success": True, "url": url}

        error = self._read_runtime_error(project_folder, port)
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
        return {"success": False, "error": error}

    def _find_available_port(self, start_port):
        for port in range(start_port, start_port + self.PORT_SEARCH_LIMIT):
            if self._is_port_available(port):
                return port
        raise RuntimeError(f"No free port found starting from {start_port}.")

    def _is_port_available(self, port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((self.HOST, port))
            except OSError:
                return False
        return True

    def _wait_for_port(self, port, timeout=10):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.5)
                if sock.connect_ex((self.HOST, port)) == 0:
                    return True
            time.sleep(0.25)
        return False

    def _read_runtime_error(self, project_folder, port):
        log_path = self._runtime_log_path(project_folder)
        if not os.path.exists(log_path):
            return f"App did not become ready on port {port}."

        try:
            with open(log_path, "r", encoding="utf-8") as handle:
                content = handle.read().strip()
        except OSError:
            return f"App did not become ready on port {port}."

        if not content:
            return f"App did not become ready on port {port}."

        return content[-1200:]

    def _runtime_log_path(self, project_folder):
        return os.path.join(project_folder, ".ai_agent_runtime.log")

    def read_project_metadata(self, project_folder):
        metadata_path = self._metadata_path(project_folder)
        if not os.path.exists(metadata_path):
            return {"original_task": "", "updates": [], "chat_history": []}

        try:
            with open(metadata_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return {"original_task": "", "updates": [], "chat_history": []}

        data.setdefault("original_task", "")
        data.setdefault("updates", [])
        data.setdefault("chat_history", [])
        return data

    def write_project_metadata(self, project_folder, original_task=None, update_request=None, chat_history=None):
        os.makedirs(project_folder, exist_ok=True)
        metadata = self.read_project_metadata(project_folder)

        if original_task:
            metadata["original_task"] = original_task
        if update_request:
            metadata.setdefault("updates", []).append(update_request)
            metadata["updates"] = metadata["updates"][-10:]
        if chat_history is not None:
            metadata["chat_history"] = chat_history[-40:]

        with open(self._metadata_path(project_folder), "w", encoding="utf-8") as handle:
            json.dump(metadata, handle, indent=2)

    def append_chat_history(self, project_folder, entries):
        if not entries:
            return

        metadata = self.read_project_metadata(project_folder)
        history = metadata.get("chat_history", [])
        history.extend(entries)
        self.write_project_metadata(project_folder, chat_history=history)

    def build_update_prompt(self, project_folder, modification):
        metadata = self.read_project_metadata(project_folder)
        original_task = metadata.get("original_task", "") or "Unknown project goal"
        updates = metadata.get("updates", [])
        recent_updates = "\n".join(f"- {item}" for item in updates[-5:]) or "- No previous updates recorded"

        return (
            f"Original project goal:\n{original_task}\n\n"
            f"Previous project updates:\n{recent_updates}\n\n"
            f"New user request:\n{modification}\n\n"
            "Apply the new request to the existing project. Preserve working features unless the new request changes them. "
            "If the request is vague, infer the smallest useful change that fits the current project and improve the current UI/feature instead of replacing the whole app."
        )

    def get_project_snapshot(self, project_folder, max_chars=14000):
        base = Path(project_folder)
        if not base.exists():
            return ""

        sections = []
        total = 0
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            if any(part in self.IGNORED_DIRS for part in path.parts):
                continue
            if path.name in self.IGNORED_FILES:
                continue

            rel_path = path.relative_to(base).as_posix()
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue

            section = f"\nFILE: {rel_path}\n{text}\n"
            if total + len(section) > max_chars:
                remaining = max_chars - total
                if remaining > 100:
                    sections.append(section[:remaining])
                break

            sections.append(section)
            total += len(section)

        return "".join(sections)

    def _metadata_path(self, project_folder):
        return os.path.join(project_folder, self.METADATA_FILE)
