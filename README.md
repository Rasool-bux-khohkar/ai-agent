# AI Agent Project Generator

This project is a FastAPI-based AI app that generates software projects from a user prompt, keeps project history, and updates existing projects from a single-page React UI.

## What This Project Does

- Creates a new project from a natural-language request
- Saves generated files into `project_output/<project_name>/`
- Stores project memory:
  - original project goal
  - recent update requests
- Updates an existing project with follow-up instructions
- Uses retrieval plus project snapshots so the AI can understand earlier work
- Auto-retries when the model returns broken JSON
- Auto-validates generated Python apps and attempts a repair pass when needed

## Main Stack

- Backend: FastAPI
- Frontend: React SPA loaded from CDN
- AI model: `gemini-2.5-flash`
- AI SDK: `google-genai`
- Retrieval store: `chromadb`
- Embeddings: `sentence-transformers` with `all-MiniLM-L6-v2`
- Server: `uvicorn`
- Templates: `jinja2`

## Core Files

- [app.py](/abs/path/e:/AI/ai-agent/app.py)
  Main FastAPI app, API routes, SPA shell route, project generation/update orchestration.

- [services/agent_service.py](/abs/path/e:/AI/ai-agent/services/agent_service.py)
  AI integration layer. Builds prompts, calls Gemini, cleans/parses model output, retries malformed responses.

- [services/project_service.py](/abs/path/e:/AI/ai-agent/services/project_service.py)
  File saving, dependency install, validation, project metadata, project snapshot building.

- [rag.py](/abs/path/e:/AI/ai-agent/rag.py)
  Project indexing and retrieval for project-specific context.

- [config.py](/abs/path/e:/AI/ai-agent/config.py)
  Loads `.env` values and exposes config helpers.

- [static/app.js](/abs/path/e:/AI/ai-agent/static/app.js)
  Single-page React frontend.

- [static/style.css](/abs/path/e:/AI/ai-agent/static/style.css)
  UI styling.

## Model and AI Flow

The app currently uses:

- Model: `gemini-2.5-flash`

Generation flow:

1. User enters a project request.
2. The app detects a language hint from the request.
3. Gemini is asked to return project files as JSON.
4. If the response is malformed, the app automatically retries with the parse error and the previous bad output.
5. Files are saved to disk.
6. The project is indexed for retrieval.
7. Python projects are validated with `py_compile`.
8. If validation fails, Gemini gets the validation error plus retrieved project context and tries to repair the files.

Update flow:

1. User selects an existing project.
2. The app loads:
   - original project goal
   - recent update history
   - retrieved project context from RAG
   - current project snapshot from files on disk
3. Gemini receives that context plus the new request.
4. Updated files are written.
5. The app validates and auto-repairs if necessary.

## RAG: What It Is Doing Here

RAG is not the only memory mechanism.

The app keeps project continuity using three things:

- Metadata memory
  Saved in `.ai_agent_project.json` inside each generated project.

- File snapshot
  A direct snapshot of current project files is sent back to the model.

- RAG retrieval
  Relevant chunks from the current project are retrieved from ChromaDB.

So:

- Project history comes mainly from metadata plus file snapshot
- Relevant code recall comes from RAG
- Together they help follow-up requests like `ui change it` or `add edit feature too here`

## Tools and APIs Used

### Python Packages

Defined in [requirements.txt](/abs/path/e:/AI/ai-agent/requirements.txt):

- `fastapi`
- `uvicorn`
- `jinja2`
- `google-genai`
- `chromadb`
- `sentence-transformers`

### External Services

- Gemini API
  Used through `google-genai`

### Internal APIs

The FastAPI app exposes:

- `GET /`
  Loads the React app shell

- `GET /project/{project_name}`
  Loads the same React app shell with an initial selected project

- `GET /api/projects`
  Lists known projects

- `POST /api/projects`
  Creates a new project

- `GET /api/project/{project_name}`
  Gets project state

- `POST /api/project/{project_name}/update`
  Applies a project update

## Environment Variables

Create a `.env` file from [.env.example](/abs/path/e:/AI/ai-agent/.env.example):

```env
GEMINI_API_KEY=your_gemini_api_key_here
FLASK_SECRET_KEY=replace_with_a_long_random_secret
```

Note:

- `FLASK_SECRET_KEY` is still the current env var name even though the app now uses FastAPI
- it is only being used as a generic app secret in config

## How To Run

1. Create and activate a virtual environment.
2. Install dependencies:

```powershell
pip install -r requirements.txt
```

3. Configure `.env`
4. Start the app:

```powershell
python app.py
```

5. Open:

```text
http://127.0.0.1:8000
```

## Simple Demo

### Demo 1: Browser

1. Click `Create New Chat`
2. Enter project name:
   `todo_app`
3. Enter request:
   `Build a Flask todo app with add, edit, delete, complete, and a polished UI.`
4. Click `Generate Project`
5. Select the created project from the left side
6. In update mode, try:
   `ui change it with a cleaner card layout`
7. Then try:
   `add edit feature too here`

### Demo 2: API

Create project:

```powershell
Invoke-RestMethod `
  -Method Post `
  -Uri http://127.0.0.1:8000/api/projects `
  -ContentType "application/json" `
  -Body '{"project_name":"todo_api_demo","task":"Build a Flask todo app with add, edit, delete, and complete actions"}'
```

Update project:

```powershell
Invoke-RestMethod `
  -Method Post `
  -Uri http://127.0.0.1:8000/api/project/todo_api_demo/update `
  -ContentType "application/json" `
  -Body '{"modification":"add edit feature too here"}'
```

Fetch project state:

```powershell
Invoke-RestMethod `
  -Method Get `
  -Uri http://127.0.0.1:8000/api/project/todo_api_demo
```

## Current Limitations

- React is loaded from CDN, not bundled locally
- `run_app()` starts generated projects but does not manage process lifecycle
- validation currently focuses on Python syntax via `py_compile`
- the env var name `FLASK_SECRET_KEY` should ideally be renamed later to a framework-neutral name like `APP_SECRET_KEY`

## Recommended Next Improvements

- Rename `FLASK_SECRET_KEY` to `APP_SECRET_KEY`
- Add local frontend bundling instead of CDN React
- Add better runtime health checks for generated projects
- Add project file viewer in the UI
- Add versioned update history with timestamps
