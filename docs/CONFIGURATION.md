# Configuration

Most people need no configuration: models are chosen on the Agents page, keys on the Tool page, and the context window in Settings. Environment variables are for changing defaults. Put them in a `.env` file in the repository root (start from `.env.example`) or export them before starting, then restart the backend. A value in `.env` takes priority over the same setting on the Tool page.

## 1. Environment variables

### Basics

| Variable | Default | Meaning |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Ollama's OpenAI-compatible address |
| `OLLAMA_MODEL` | `qwen3:1.7b` | model for an Agent that has none chosen |
| `LOCAL_AGENT_DB_PATH` | `data/local_agent.db` | the SQLite database |
| `AGENT_WORKSPACE` | `~/AgentWorkspace` | files, project folders and the app's own state (`.agent_state`) |
| `LOCAL_AGENT_HOST`, `LOCAL_AGENT_PORT` | `127.0.0.1`, `8000` | where the backend listens; keep it on 127.0.0.1, the API has no login |
| `SERPAPI_API_KEY` | empty | web search key (also settable on the Tool page) |
| `LOCAL_AGENT_INPUT_SEARCH_ROOTS` | empty | extra folders (separated by `:`) searched when a message names a file by name |
| `LOCAL_AGENT_RUN_DIR`, `LOCAL_AGENT_LOG_DIR` | `.local-agent-run`, `.local-agent-run/logs` | process files and logs |
| `LOCAL_AGENT_DISABLE_OPEN_FOLDER` | unset | `1` stops "Open folder" from opening Finder (for servers and tests) |

### Main Agent (chat)

| Variable | Default | Meaning |
|---|---|---|
| `LOCAL_AGENT_MAIN_MAX_ITERATIONS` | `16` | model rounds per message |
| `LOCAL_AGENT_MAIN_MAX_TOOL_INVOCATIONS` | `24` | tool calls per message |
| `LOCAL_AGENT_TOOL_TIMEOUT_SECONDS` | `120` | one tool call in chat (minimum 10) |
| `LOCAL_AGENT_MAIN_THINK_MODE` | `auto` | thinking for chat answers: `auto`, `on` or `off` |

### Projects

| Variable | Default | Meaning |
|---|---|---|
| `LOCAL_AGENT_QUICK_PROJECT` | `1` | `0` turns off creating a project from a chat message |
| `LOCAL_AGENT_QUICK_PROJECT_FAST_PATH` | `0` | `1` restores the old one-step project draft |
| `LOCAL_AGENT_QUICK_DRAFT_TIMEOUT_SECONDS` | `300` | drafting the project card |
| `LOCAL_AGENT_PLANNER_STEP_TIMEOUT_SECONDS` | `1200` | one planner step |
| `LOCAL_AGENT_MAX_PLAN_TASKS` | `8` | most Tasks in a plan |
| `LOCAL_AGENT_PROJECT_TIME_BUDGET_SECONDS` | `10800` | a whole project run (3 hours) before it pauses |
| `LOCAL_AGENT_PROJECT_TEXT_LANGUAGE` | `display` | language of plan, Task and report text: `display` (the interface language), `user` (the language of the request) or `en` |

### Specialists and QA

| Variable | Default | Meaning |
|---|---|---|
| `LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS` | `12` | tool rounds per Task attempt (4–24), scaled by the Task's size: small ×2/3, large ×1.5 |
| `LOCAL_AGENT_SPECIALIST_TASK_BUDGET_SECONDS` | `1800` | time per Task attempt, scaled the same way |
| `LOCAL_AGENT_SPECIALIST_TIMEOUT_SECONDS` | `600` | one model call |
| `LOCAL_AGENT_SPECIALIST_TOOL_RESULT_MAX_CHARS` | `8000` | how much of one tool result the Specialist sees |
| `LOCAL_AGENT_QA_MAX_TOOL_ROUNDS` | `8` | QA review rounds |
| `LOCAL_AGENT_QA_TIME_BUDGET_SECONDS` | `600` | QA review time |
| `LOCAL_AGENT_PYTHON_RUN_TIMEOUT` | `60` | one `python_run` call |
| `LOCAL_AGENT_PYTHON_SANDBOX` | `on` | `off` turns off the `python_run` sandbox (both layers) |

### Generation and context

| Variable | Default | Meaning |
|---|---|---|
| `LOCAL_AGENT_SEED` | `42` | fixed seed for planning and checks, or `off` |
| `LOCAL_AGENT_THINK_NUM_PREDICT` | `6144` | output allowance when thinking is on (minimum 1024) |
| `LOCAL_AGENT_CONTEXT_BUDGET_TOKENS` | `16384` | budget used to decide when to refresh the chat summary (section 3) |
| `LOCAL_AGENT_SUMMARY_TRIGGER_MESSAGES` | `10` | new messages before the summary is refreshed |
| `LOCAL_AGENT_SUMMARY_KEEP_RECENT_MESSAGES` | `8` | recent messages always sent word for word |
| `LOCAL_AGENT_COMPACTION_FAILURE_COOLDOWN_SECONDS` | `600` | wait after a failed summary before trying again (minimum 60) |

Logging variables (`LOG_*`) are in [Backend Logging](#backend-logging). Why the budgets exist and what happens when one runs out: [Project execution](architecture/PROJECT_EXECUTION.md).

## 2. Ollama model and runtime context settings

Ollama must be running and the selected model must be installed locally. Settings and Agent Management discover installed Ollama models. Download a model with:

```bash
ollama pull <model-name>
ollama list
```

`OLLAMA_MODEL` is the fallback model. Per-Agent model assignments may override it.

Runtime settings are stored per model in the app's state folder. The Settings UI exposes these values:

| Setting | Default | Description |
|---|---:|---|
| Target Runtime Context (`num_ctx`) | `32768` | Context window requested when loading the Ollama model |
| Application Budget | `28672` | Input-token allowance used by request assembly |
| Output Reserve | `4096` | Additional headroom reserved for model output |
| Warning threshold | `80%` | Context Monitor warning threshold |
| Recovery threshold | `70%` | Configured threshold value; does not represent a complete recovery controller |
| Keep Alive | `10m` | Ollama model keep-alive setting |

Application Budget plus Output Reserve must not exceed Target Runtime Context. The request assembler receives the combined envelope and accounts for Output Reserve when calculating available input/history capacity. The effective loaded runtime context is inspected separately through Ollama runtime status (`/api/ps`). Request assembly uses the saved Application Budget and Output Reserve settings; the runtime window should not be confused with the application input allowance.

Actual token counts are persisted when Ollama returns usage information. Otherwise the application records an estimate. The built-in estimate is approximate and is not a model-specific tokenizer.

## 3. Rolling-summary environment variables

The following legacy environment variables affect rolling-summary refresh logic:

| Variable | Default | Purpose |
|---|---:|---|
| `LOCAL_AGENT_CONTEXT_BUDGET_TOKENS` | `16384` | Legacy/default budget used by the summary-trigger calculation |
| `LOCAL_AGENT_SUMMARY_TRIGGER_MESSAGES` | `10` | Number of new messages before a summary refresh is considered |
| `LOCAL_AGENT_SUMMARY_KEEP_RECENT_MESSAGES` | `8` | Recent messages retained verbatim by the summary routine |

Automatic summary refresh is considered when the new-message threshold is reached or the estimated combined context reaches 60% of the configured legacy summary budget. The primary request input/output envelope is configured per model in Ollama Runtime Settings.

## 4. Tools, keys and web search

Open **Tools** in the app. It has five tabs:

- **Built-in tools** — tool groups that ship with the app (files, Excel, Python, database, web search, PDF, OCR). You can enable or disable a group, pick its provider, change its settings and the description the model reads, and run a test.
- **API tools** — your own HTTPS endpoints. Authentication can be none, a Bearer header, a custom header (for example `X-API-KEY`) or a query parameter (for example `api_key`). Fixed parameters are sent on every call; result fields keep only the parts of the response the model needs. "Service on this computer" allows a `localhost`/`127.0.0.1` endpoint that you run yourself; other private addresses stay blocked.
- **Keys & connections** — credentials. Values are stored in `~/AgentWorkspace/.agent_state/secrets.json` with owner-only permissions and are never shown again in full (only the last four characters). A variable in `.env` with the same name (for example `SERPAPI_API_KEY`) takes priority.
- **Capability** — which tool groups each Capability brings and whether it is available. A Capability whose tools need setup or are disabled grants nothing until that is fixed.
- **System tools** — the Main Agent's project workflow tools (read only).

Web search uses SerpApi (Google results; the free plan has 250 searches a month). Add the key under Keys & connections, or in `.env`:

```dotenv
SERPAPI_API_KEY=your_actual_key
```

Without a key, web search shows "Needs setup"; local chat and model execution do not need it.

### Python libraries

`python_run` uses the backend's own Python (the project `.venv`), which starts with the standard library and `openpyxl` only. Tools → Built-in tools → Python → **Libraries** shows the approved list — data analysis (pandas, numpy, scipy, statsmodels, scikit-learn, matplotlib) and documents (pypdf, pdfplumber, pypdfium2, python-docx, reportlab) — with the installed version of each, and installs missing ones with one click. You can add other packages to the list there; check the spelling, because `pip install` runs code from the internet.

Agents can only *request* packages from that list (the `request_python_packages` tool). By default you approve each request with the Install button in the chat or on the Tool page; with "Let Agents install listed libraries without asking" switched on, the system installs listed packages straight away. Nothing outside the list is ever installed by an Agent.

To install the same set by hand:

```bash
.venv/bin/python -m pip install -r requirements-analysis.txt
``` Requests about weather, news, exchange rates, prices or "today" give the Main Agent the search tool automatically; Specialists get it through the Web Search Capability.

### OCR and images (V2.22.8)

The **OCR** tool group reads the text in images (PNG, JPG, HEIC, TIFF, BMP, WebP) and scanned PDFs with Apple Vision, which is part of macOS: nothing is downloaded and nothing leaves the computer. It needs `pyobjc-framework-Vision` (installed by the start script from `backend/requirements.txt`, on macOS only); scanned PDF pages also need `pypdfium2` (Python → Libraries). On other systems the group shows "Needs setup".

- `ocr_extract_text(path, pages?)` returns the text of each page in reading order; columns of a table that are far apart are joined with ` | `. At most 20 pages per call; images larger than 4000 px are scaled down. PDF pages that have a text layer are read directly.
- `image_describe(path, question?)` sends the image to the Agent's own model (the model must support images; `qwen3.5:4b` does) and returns what it shows. It takes tens of seconds and is the model's reading, not recognised text.
- The **OCR** Capability grants both. It is given by default to Data Analyst, Excel Specialist, Research Agent and QA Agent (on an upgrade, once; removing it again on the Agents page is kept).
- In Chat, an attached image or scanned PDF goes into the turn as its recognised text; when it has fewer than 30 characters of text it is treated as a photo and the model describes it. The Main Agent replies with a short summary and what can be done next (a table, a translation, particular values). Numbers in that summary are checked against the recognised text.
- Results are cached by file content in `~/AgentWorkspace/.agent_state/ocr/`; deleting that folder is safe.
- Attachments stay with the next three turns of a Chat (until other files are attached), so "turn these into a Word document" works as a follow-up.
- Files from a Chat are written with `export_file` (next section).

### Files in any common format (V2.22.9)

The **File export** tool group has one tool, `export_file(filename, format, document | sheets | slides, title?)`. The model writes the content in one of three shapes and names the format; the system turns it into the file and opens the file again to check it before reporting success.

| Format | Needs (Python → Libraries) | Best content shape |
|---|---|---|
| `docx` Word | python-docx | document (Markdown) |
| `pdf` | reportlab (Chinese uses the built-in STSong-Light font) | document |
| `xlsx` Excel | openpyxl (installed with the backend) | sheets `[{name, headers, rows}]` |
| `csv` | — (one file per sheet, UTF-8 with BOM for Excel) | sheets |
| `pptx` PowerPoint | python-pptx | slides `[{title, bullets, table?, notes?}]` |
| `md`, `html`, `txt` | — | document |

- Any shape works for any format: the `| tables |` of a document become Excel sheets, its headings become slides, sheets become tables in Word or PDF. Long slide lists and tables continue on the next slide.
- The model picks the format from the user's words. Formats the user names ("转成 PDF 和 Excel") win, and all of them are made from the same content in one call; "不要 PDF" does not count. A named format whose library is missing is skipped with what to install; the others are still made.
- A format whose library is missing still appears in the tool's format list; choosing it returns which package to install. Adding a format is one entry in `RENDERERS` in `backend/tools/file_export.py`.
- **In Chat** the Main Agent always has the tool, and so does a Specialist delegated from the Chat if it holds File management, Excel processing or Python execution (QA never). Files go to a temporary workspace of the Chat and the reply shows a Download button for each, including files a delegated Specialist wrote.
- **In a Project Task** the file goes to the Project's artifacts directory, next to what `python_run` and `excel_create_workbook` write.
- The delegate tool now lists the tools a Specialist really has in that scope: outside a Project, `excel_create_workbook`, `excel_inspect_workbook` and `python_run` are not listed, because they need a Project.

### Reading files and ZIP archives (V2.22.10)

Attachments and workspace files are read through one reader table (`backend/tools/attachment_readers.py`):

| Type | Read as |
|---|---|
| Word `.docx` | headings, lists and tables in document order (python-docx) |
| Excel `.xlsx` / `.xlsm` | every sheet as a table, up to 5,000 rows each (openpyxl) |
| PowerPoint `.pptx` | slide by slide: title, bullets, tables, notes (python-pptx) |
| PDF, images | text layer, or OCR on macOS |
| CSV / TSV, web pages, text and source files | tables / text; UTF-8 or GBK |
| `.zip` | file list; unpacked as described below |

- **Long files**: the attached files of a turn share 30,000 characters (3,000–12,000 each). Each shows an overview line and its beginning, and says what is not shown. Agents read the rest with `read_document(path, part)` in parts of about 8,000 characters, and later PDF pages with `read_document(path, pages=[21, …])`.
- **ZIP attached in a Chat**: unpacked automatically into the Chat's workspace (`chat-files/inputs/<name>-<hash>/`), listed, and the first readable files previewed. Archives inside it stay packed until `archive_extract` is called on them.
- **`archive_extract(path)`** unpacks a ZIP (in a Project Task into `artifacts/extracted/`). **`archive_create(filename, files?)`** packs the named files or folders, or everything made so far, into a ZIP with a Download button (in a Project Task, into the artifacts directory).
- **Safety**: entries whose path would leave the folder are refused; links, password-protected entries, `__MACOSX`, `._*` and `.DS_Store` are skipped; at most 2,000 files, 500 MB in total, 200 MB per file and a compression ratio of 200, counted while writing. Names stored in GBK or UTF-8 without the UTF-8 flag are decoded.
- **Download all (ZIP)**: on the Project overview and in the completion message. It packs the Project's artifacts directory, leaving out hidden files and `extracted/`.
- A Chat keeps one workspace for all its turns: `outputs/` (files to download) and `inputs/` (unpacked archives).

### Image files (V2.22.12)

The **Images** tool group handles image files themselves (text in an image is OCR, what it shows is `image_describe`):

- `image_inspect(path)`: format, pixels, file size, colour mode, transparency, frames, DPI, EXIF orientation, camera and date taken.
- `image_convert(paths, format?, max_width?, max_height?, quality?, filename?)`: PNG, JPEG, WebP, TIFF, BMP or GIF; scales down to fit (never up), turns phone photos upright, flattens transparency to white for JPEG, quality 30–100 (default 85). Up to 50 images per call.
- Needs Pillow. HEIC photos use `pillow-heif` if installed, otherwise macOS `sips`.
- Given by default to Data Analyst, Excel Specialist, Research Agent and File Manager (Capability "Image processing"); QA can only inspect.

### Interface language (V2.22.11)

Settings → Language (English by default, Chinese, or follow the computer) decides the language of everything you read: interface labels, error messages, notices in chats, the activity lines under replies, and what the models write. Proper nouns stay as they are (Local Agent, Main Agent, Specialist, QA Agent, Ollama, tool and model names). Content taken from your files keeps its own language unless you ask for a translation.

- Frontend text: `tx("中文", "English")`; backend values shown in the interface: `enumText()` and `statusText()` in `frontend/src/i18n.js`.
- Backend messages the interface shows are written in English in the code and translated through the catalogue in `backend/core/messages.py`. Add a line there when you add a user-facing message; values in the message use `{}`.
- `LOCAL_AGENT_PROJECT_TEXT_LANGUAGE`: language of the project text the models write (name, objective, requirement checklist, plan, Task names and briefs). Default `display` follows Settings → Language; `en` always English; `user` the language you write in.

## 5. Data locations

| Data | Default location |
|---|---|
| SQLite business records and Chat messages | `data/local_agent.db` |
| Agent state and configuration | `~/AgentWorkspace/.agent_state/` |
| Managed workspaces | `workspaces/` under the repository |
| Shared outputs | `global/outputs/` |
| Runtime logs and PID files | `.local-agent-run/` |

These locations can contain user data. Back them up before maintenance and do not commit them to a public repository.


## Backend Logging

Backend logging is configured in the `Logging Configuration` section near the
top of `START_LOCAL_AGENT.command`. See
[Structured Logging Architecture](architecture/STRUCTURED_LOGGING.md) for
logging modes, channels, JSONL fields, rotation, and retention settings.
Restart the backend for launcher changes to take effect.
