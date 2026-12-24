# Troubleshooting

Logs are in `.local-agent-run/` in the repository: `backend-startup.stderr.log` and `frontend.log` for start-up, and `logs/` for the running backend (`app.jsonl`, `error.jsonl`, `model_runtime.jsonl` for every model call, `access.jsonl`). How to read them: [Structured logging](architecture/STRUCTURED_LOGGING.md).

## Starting

**The start script stops with an error.** It prints which check failed (Python, Node.js, npm, packages, a port). Python must be 3.10 or newer, Node.js 20.19+ or 22.13+. If packages failed to install, run `.venv/bin/python -m pip install -r backend/requirements.txt` and read pip's error.

**Port 8000 or 5173 is in use.** The scripts do not stop programs they did not start. `lsof -i :8000` shows what holds the port; stop that program yourself, or set `LOCAL_AGENT_PORT`.

**The page opens but nothing loads.** The backend is not answering. Check `backend-startup.stderr.log`; open <http://127.0.0.1:8000/docs> to see whether the backend is up.

**A database migration fails.** Do not delete the database first. Copy `data/local_agent.db` somewhere safe, then read the error at the end of `backend-startup.stderr.log`. Migrations are in `backend/db/migrations/` and are never edited after release; see [Database](architecture/DATABASE.md).

## Ollama and models

**"Ollama is not reachable"**, or no models are listed: start the Ollama app, then check `curl http://localhost:11434/api/tags`. If Ollama runs elsewhere, set `OLLAMA_BASE_URL`.

**"Model not installed".** The model chosen for an Agent must be in `ollama list`. Run `ollama pull <model>` or choose another model on the Agents page.

**Answers stop, or calls fail with a connection error during a project.** Usually the Mac ran out of memory and Ollama unloaded or restarted the model. Close large applications, use a smaller model or a smaller context window (Settings), and press **Continue execution** on the project.

**A model's answer is cut off, or the Context panel shows nearly full.** Lower the application budget or raise `num_ctx` in Settings, for that model; the panel shows what takes the space (system, project, summary, chat).

## Projects

**A project paused.** The project page says why and what to do. The common causes:

- *Out of tool rounds* (a Task used its 12 rounds, more for large Tasks). Pressing Continue execution starts a new attempt that is told what the last one did. If one Task keeps running out, the Task is too big for the model: edit it into smaller Tasks or use a larger model. `LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS` raises the limit (up to 24).
- *Three failed attempts.* Retries are counted in windows of three; Continue execution opens a new window. Read the last attempt's error on the Task first.
- *The model returned an empty or malformed tool call.* Small models do this now and then; Continue execution normally gets past it. If it repeats, use a 4B model or larger.
- *Time budget used up* (3 hours per run). Continue execution resumes.

**A Task says a Python library is missing.** Approve the request in the chat or on the Tool page (Tools → Built-in tools → Python → Libraries), or install it with `.venv/bin/python -m pip install <name>`, then continue.

**The report's numbers look wrong.** Reports are checked against the computed results, and a mismatch is shown as a warning on the project. Open the Task outputs to see the computed values.

## Files

**An export says a format needs a library** (Word, PDF, PowerPoint): install `python-docx`, `reportlab` or `python-pptx`. The message names the library.

**A scanned PDF or a photo gives no text.** OCR uses macOS Vision through `pyobjc-framework-Vision` (installed by the start script on macOS) and `pypdfium2` for PDF pages. Long documents are read in full up to a budget; the answer says when it stopped early and how to read the rest.

**A ZIP is refused.** Encrypted archives, paths that would leave the target folder, and archives that unpack to more than the size limit are refused on purpose; the message says which.

**A HEIC photo cannot be opened.** Install `pillow-heif`, or let macOS convert it (the app uses `sips` when the library is missing).

**Web search says "Needs setup".** Add a SerpApi key under Tools → Keys & connections. Chat and projects work without it.

## Reporting a problem

Open an issue with the version (sidebar), what you did, what you expected, and the relevant lines from `logs/error.jsonl`. Remove file names, paths and data you do not want public.
