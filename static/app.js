const e = React.createElement;

function App() {
  const initialProjectName = window.__INITIAL_PROJECT_NAME__ || null;
  const [projects, setProjects] = React.useState([]);
  const [selectedProject, setSelectedProject] = React.useState(null);
  const [projectName, setProjectName] = React.useState(initialProjectName || "");
  const [task, setTask] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [status, setStatus] = React.useState(null);
  const [messages, setMessages] = React.useState([]);
  const [mode, setMode] = React.useState(initialProjectName ? "update" : "create");
  const messageListRef = React.useRef(null);
  const abortControllerRef = React.useRef(null);
  const lastSubmittedTaskRef = React.useRef("");
  const activeRequestIdRef = React.useRef(0);
  const currentServerRequestIdRef = React.useRef(null);

  React.useEffect(() => {
    loadProjects();
    if (initialProjectName) {
      loadProject(initialProjectName);
    }
  }, []);

  React.useEffect(() => {
    if (!messageListRef.current) {
      return;
    }
    messageListRef.current.scrollTop = messageListRef.current.scrollHeight;
  }, [messages, busy]);

  async function request(url, options) {
    const response = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await response.json();
    if (!response.ok || !data.ok) {
      throw new Error(data.message || "Request failed.");
    }
    return data;
  }

  async function loadProjects() {
    try {
      const data = await request("/api/projects", { method: "GET" });
      setProjects(data.projects || []);
    } catch (error) {
      setStatus({ type: "error", message: error.message });
    }
  }

  async function loadProject(name) {
    try {
      const data = await request(`/api/project/${encodeURIComponent(name)}`, { method: "GET" });
      activeRequestIdRef.current += 1;
      abortControllerRef.current = null;
      currentServerRequestIdRef.current = null;
      setBusy(false);
      setSelectedProject(data.project);
      setProjectName(data.project.project_name || name);
      setMode("update");
      setTask("");
      setMessages(hydrateMessages(data.project.metadata && data.project.metadata.chat_history));
      setStatus(null);
      window.history.replaceState({}, "", `/project/${encodeURIComponent(name)}`);
    } catch (error) {
      setStatus({ type: "error", message: error.message });
    }
  }

  function startNewProject() {
    activeRequestIdRef.current += 1;
    abortControllerRef.current = null;
    currentServerRequestIdRef.current = null;
    setBusy(false);
    setSelectedProject(null);
    setProjectName("");
    setTask("");
    setMode("create");
    setStatus(null);
    setMessages([]);
    window.history.replaceState({}, "", "/");
  }

  async function handleSubmit(event) {
    event.preventDefault();
    if (busy) {
      return;
    }

    const text = task.trim();
    if (!text) {
      return;
    }

    const activeMode = selectedProject ? "update" : mode;
    const controller = new AbortController();
    const requestId = activeRequestIdRef.current + 1;
    const clientRequestId = `req-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    activeRequestIdRef.current = requestId;
    abortControllerRef.current = controller;
    currentServerRequestIdRef.current = clientRequestId;
    lastSubmittedTaskRef.current = text;
    setBusy(true);
    setStatus(null);
    setTask("");
    setMessages((existing) =>
      existing.concat(
        userMessage(`user-${Date.now()}`, text)
      )
    );

    try {
      if (activeMode === "create") {
        const data = await request("/api/projects", {
          method: "POST",
          body: JSON.stringify({ project_name: projectName, task: text, client_request_id: clientRequestId }),
          signal: controller.signal,
        });
        if (activeRequestIdRef.current !== requestId) {
          return;
        }
        setProjects(data.projects || []);
        setSelectedProject(data.project);
        setProjectName(data.project.project_name || "");
        setMode("update");
        setMessages(hydrateMessages(data.project.metadata && data.project.metadata.chat_history));
        window.history.replaceState({}, "", `/project/${encodeURIComponent(data.project.project_name)}`);
      } else {
        const targetName = selectedProject ? selectedProject.project_name : projectName;
        const data = await request(`/api/project/${encodeURIComponent(targetName)}/update`, {
          method: "POST",
          body: JSON.stringify({ modification: text, client_request_id: clientRequestId }),
          signal: controller.signal,
        });
        if (activeRequestIdRef.current !== requestId) {
          return;
        }
        setProjects(data.projects || []);
        setSelectedProject(data.project);
        setMessages(hydrateMessages(data.project.metadata && data.project.metadata.chat_history));
      }

      setStatus(null);
    } catch (error) {
      if (activeRequestIdRef.current !== requestId) {
        return;
      }
      if (error.name === "AbortError") {
        setTask(lastSubmittedTaskRef.current);
        return;
      }

      setMessages((existing) =>
        existing.concat(
          assistantMessage(
            `error-${Date.now()}`,
            `I hit a problem while working on this request: ${error.message}`
          )
        )
      );
      setStatus(null);
    } finally {
      if (activeRequestIdRef.current === requestId) {
        abortControllerRef.current = null;
        currentServerRequestIdRef.current = null;
        setBusy(false);
      }
    }
  }

  function handleStop() {
    if (!abortControllerRef.current) {
      return;
    }
    activeRequestIdRef.current += 1;
    abortControllerRef.current.abort();
    const serverRequestId = currentServerRequestIdRef.current;
    abortControllerRef.current = null;
    currentServerRequestIdRef.current = null;
    setBusy(false);
    setTask(lastSubmittedTaskRef.current);
    if (serverRequestId) {
      fetch(`/api/requests/${encodeURIComponent(serverRequestId)}/cancel`, { method: "POST" }).catch(() => {});
    }
  }

  const projectPills = projects.map((project) =>
    e(
      "button",
      {
        key: project.name,
        type: "button",
        className: `project-pill ${selectedProject && selectedProject.project_name === project.name ? "active" : ""}`,
        onClick: () => loadProject(project.name),
      },
      e("span", { className: "project-pill-name" }, project.name),
      e("span", { className: "project-pill-task" }, project.original_task || "Saved project")
    )
  );

  const currentProjectDetails = selectedProject
    ? [
        `Project: ${selectedProject.project_name}`,
        selectedProject.project_url ? `Preview: ${selectedProject.project_url}` : "Preview: not available",
        selectedProject.metadata && selectedProject.metadata.original_task
          ? `Original goal: ${selectedProject.metadata.original_task}`
          : "Original goal: not saved",
      ]
    : [
        `Mode: ${mode === "create" ? "new build" : "update"}`,
        `Project name: ${projectName || "not set yet"}`,
        `Ready for a new request`,
      ];

  const submitLabel = busy ? "Stop request" : selectedProject ? "Update project" : "Create project";
  const hasConversation = messages.length > 0 || busy;

  return e(
    "div",
    { className: "shell" },
    e(
      "aside",
      { className: "sidebar" },
      e("div", { className: "brand-kicker" }, "AI Build Studio"),
      e("h1", { className: "brand-title" }, "Build apps by chatting"),
      e(
        "p",
        { className: "sidebar-copy" },
        "Describe what you want to build or change, and the app will handle the request."
      ),
      e(
        "div",
        { className: "sidebar-actions" },
        e(
          "button",
          { type: "button", className: "new-chat-button", onClick: startNewProject },
          "New Build"
        )
      ),
      e("div", { className: "sidebar-label" }, "Projects"),
      e("div", { className: "project-list" }, projectPills.length ? projectPills : e("div", { className: "empty-list" }, "No projects yet.")),
      e(
        "div",
        { className: "context-card" },
        e("div", { className: "context-label" }, "Session"),
        ...currentProjectDetails.map((line, index) => e("div", { key: `${line}-${index}`, className: "context-line" }, line))
      )
    ),
    e(
      "main",
      { className: "chat-shell" },
      e(
        "section",
        { className: "surface-card hero-card" },
        e(
          "div",
          { className: "chat-header" },
          e(
            "div",
            null,
            e("div", { className: "chat-header-kicker" }, selectedProject ? "Update mode" : "Create mode"),
            e("h2", null, selectedProject ? selectedProject.project_name : "Start with a prompt")
          )
        ),
        e(
          "div",
          { className: "hero-copy" },
          selectedProject
            ? "Describe the change clearly. Keep it short and specific so the update is easier to apply."
            : "Write one clear request. Mention the stack or feature only if it matters."
        )
      ),
      hasConversation
        ? e(
            "section",
            { className: "surface-card conversation-card" },
            e(
              "div",
              { className: "message-list", ref: messageListRef },
              ...messages.map((message) =>
                e(
                  "div",
                  { key: message.id, className: `message-row ${message.role}` },
                  e("div", { className: "avatar" }, message.role === "assistant" ? "AI" : "You"),
                  e(
                    "div",
                    { className: "message-bubble" },
                    e("div", { className: "message-text" }, message.text)
                  )
                )
              ),
              busy
                ? e(
                    "div",
                    { className: "message-row assistant thinking-row" },
                    e("div", { className: "avatar" }, "AI"),
                    e(
                      "div",
                      { className: "message-bubble thinking-bubble" },
                      e("div", { className: "message-label" }, "Processing"),
                      e(
                        "div",
                        { className: "thinking-inline" },
                        e("span", { className: "thinking-text" }, "AI is thinking"),
                        e(
                          "span",
                          { className: "thinking-dots", "aria-hidden": "true" },
                          e("span", { className: "thinking-dot" }),
                          e("span", { className: "thinking-dot" }),
                          e("span", { className: "thinking-dot" })
                        )
                      )
                    )
                  )
                : null
            )
          )
        : null,
      e(
        "section",
        { className: "surface-card composer-card" },
        e(
          "form",
          { className: "composer", onSubmit: handleSubmit },
          !selectedProject
            ? e("input", {
                type: "text",
                className: "project-name-input",
                value: projectName,
                onChange: (event) => setProjectName(event.target.value),
                placeholder: "Project name",
                disabled: busy,
              })
            : null,
          e(
            "div",
            { className: "composer-input-wrap" },
            e("textarea", {
              value: task,
              onChange: (event) => setTask(event.target.value),
              placeholder: selectedProject
                ? "Tell the AI what to change, improve, add, or redesign..."
                : "Describe the app you want to build. Example: create a school management system with dashboard, login, attendance, fees, and reports.",
              rows: 3,
              disabled: busy,
            }),
            e(
              "button",
              {
                type: busy ? "button" : "submit",
                className: `icon-submit ${busy ? "is-stop" : ""}`,
                title: submitLabel,
                "aria-label": submitLabel,
                onClick: busy ? handleStop : undefined,
              },
              busy ? e(StopIcon, null) : e(SubmitIcon, null)
            )
          )
        )
      )
    )
  );
}

function assistantMessage(id, text) {
  return { id, role: "assistant", text };
}

function userMessage(id, text) {
  return { id, role: "user", text };
}

function hydrateMessages(history) {
  if (!Array.isArray(history)) {
    return [];
  }

  return history
    .filter((entry) => entry && typeof entry.text === "string" && (entry.role === "user" || entry.role === "assistant"))
    .filter((entry, index, items) => {
      if (index === 0) {
        return true;
      }
      const previous = items[index - 1];
      return previous.role !== entry.role || previous.text !== entry.text;
    })
    .map((entry, index) => ({
      id: `${entry.role}-${index}-${entry.text.length}`,
      role: entry.role,
      text: entry.text,
    }));
}

function SubmitIcon() {
  return e(
    "svg",
    { viewBox: "0 0 24 24", width: "20", height: "20", fill: "none", stroke: "currentColor", strokeWidth: "2", strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true" },
    e("path", { d: "M22 2L11 13" }),
    e("path", { d: "M22 2L15 22L11 13L2 9L22 2" })
  );
}

function StopIcon() {
  return e(
    "svg",
    { viewBox: "0 0 24 24", width: "20", height: "20", fill: "currentColor", "aria-hidden": "true" },
    e("rect", { x: "6", y: "6", width: "12", height: "12", rx: "2" })
  );
}

ReactDOM.createRoot(document.getElementById("root")).render(React.createElement(App));
