# Context and files

What a model call carries, and where every file lives. Version 2.22.12.

## Context of a model call

A Main Agent call carries the layered system prompt ([Prompt architecture](PROMPT_ARCHITECTURE.md)), the chat history after the rolling summary, the summary itself, retrieved material from other chats when the request refers to them, and the current request with its attached files. Budgets are set per model (Settings → Model & Context): the application budget for input plus an output reserve, inside the model's runtime context. History is never dropped silently: the chat is summarised (original messages stay stored), and only when that is not enough a minimal recovery profile is used. Details: [Conversation history, context and memory](../CONVERSATION_MEMORY.md).

A Specialist call carries only its compact prompt with the Task specification, and its own transcript for this attempt. QA gets its review instruction, the contract results and the Specialist's script.

## Files the user brings in

Uploads go to `~/AgentWorkspace/chat_attachments/` (50 MB per file; the same file uploaded again is reused). They are registered in the resource registry and, for a project, found by name when the project card is made.

Every type is read through one reader table (`backend/tools/attachment_readers.py`):

| Type | Read as |
|---|---|
| Word `.docx` | headings, lists and tables in document order |
| Excel `.xlsx`, `.xlsm` | every sheet as a table (up to 5,000 rows each; the rest is named) |
| PowerPoint `.pptx` | slide by slide: title, bullets, tables, notes |
| PDF | text layer, OCR for scanned pages (macOS); up to 20 pages per read, later pages on request |
| Images | OCR text; a photo with little text is described by the model |
| CSV, TSV | tables (the chat turn gets a sample and the columns) |
| Web pages, text and source files | text, UTF-8 or GBK |
| ZIP | file list; an attached ZIP is unpacked safely and its files read through the same table |

The files of one turn share a budget; each shows an overview line and its beginning, says what is not shown, and the rest is read with `read_document(path, part, pages)`. Source content is shown in its own language; it is translated only when the user asks.

ZIP archives are unpacked by `backend/tools/archive_tools.py`, which refuses paths leaving the target folder, skips links, password-protected entries and macOS resource files, stops zip bombs (2,000 files, 500 MB in total, 200 MB per file, compression ratio 200, counted while writing), decodes GBK and UTF-8 names, and keeps archives inside archives packed until asked.

## Files the system makes

| Tool | Makes |
|---|---|
| `export_file` | Word, PDF, Excel, CSV, PowerPoint, Markdown, HTML, text from one of three content shapes (document as Markdown, sheets, slides); any shape to any format; every format the user names is made in one call |
| `archive_create` | a ZIP of named files or folders, or of everything made so far in the Chat or Task |
| `image_convert` | PNG, JPEG, WebP, TIFF, BMP, GIF; resized, upright, compressed |
| `python_run`, `excel_create_workbook`, `report_build` | Project Task deliverables: data files, workbooks, charts, PDF/HTML reports |

Every file is opened again before success is reported. In a Chat, new files go to the Chat's workspace and appear under the reply with a Download button (`sys_artifacts`, `/api/artifacts/{id}/download`); in a Project Task they go to the Project's artifacts folder. A Project's deliverables download as one ZIP from the Project overview or the completion message (`/api/v1/projects/{id}/artifacts.zip`).

## Where everything lives

| Location | Contents |
|---|---|
| `~/AgentWorkspace/` (`AGENT_WORKSPACE`) | the user's workspace, shown on the Workspace page |
| `  chat_attachments/` | uploads |
| `  workspaces/<project id>/artifacts/` | a Project's input copies, deliverables, scripts and unpacked inputs (`extracted/`); the Workspace page shows these folders by Project name |
| `  .agent_state/` | settings and state, never readable by Agents: `ui_settings.json` (language, time zone, location, QA disputes), `secrets.json` (keys, owner-readable only), `specialist_agents.json` and `main_agent_config.json`, `ollama_runtime.json` and `context_settings.json`, `tool_settings.json` and `tools.json`, `project_permissions.json`, `project_prompts/<id>/`, the OCR cache, file backups |
| `workspaces/temporary/<id>/` (in the repository) | a Chat's workspace: `outputs/` (files to download), `inputs/` (unpacked archives) |
| `data/local_agent.db` | SQLite: chats and messages, projects, Tasks, runs, attempts, transcripts, checks, reviews, artifacts, prompt versions ([Database](DATABASE.md)) |
| `.local-agent-run/logs/` | JSONL logs ([Structured logging](STRUCTURED_LOGGING.md)) |

`workspaces/`, `data/`, `.local-agent-run/` and `.env` are ignored by Git.
