# Agents and tools

Who does the work, what each one may use, and how that is enforced. Version 2.22.12.

## Agents

| Agent | Role | Default capabilities |
|---|---|---|
| Main Agent | talks with the user, drafts projects, plans, delegates, answers questions about results; the only one that decides for the project | read-only tools every turn; project, file and delegation tools when the turn needs them |
| Data Analyst | data cleaning, analysis, regression, forecasting, reports | data analysis, file management, Python, OCR, images |
| Excel Specialist | workbooks, formatting, spreadsheet checks | Excel, Python, OCR, images |
| QA Agent | independent review of each Task and the final acceptance | quality assurance, OCR (read-only; never writes deliverables) |
| Research Agent | reading sources, documents and scans | OCR, images |
| File Manager | organising workspace files | file management, images |
| Developer | code and scripts | file management, data analysis |
| SQL Agent | database questions | data analysis |

Each Agent has its own model; all use the one configured Ollama endpoint. Agents are configured on the Agents page (model, capabilities, direct tools, explicit denials, role prompt); see [Agent configuration](../AGENT_CONFIGURATION.md). Capabilities added to built-in Agents in a later release are granted once on upgrade (`__granted_defaults__`) and stay removed if the owner removes them.

## Delegation and the Specialist runtime

The Main Agent delegates with `delegate_to_specialist`, either as a **temporary** job from a Chat or as a **Project Task** dispatched by the background worker. The tool's description lists, for each Specialist, the tools it really has in that scope (outside a Project there is no `python_run` or `excel_create_workbook`), so the Main Agent does not send work to an Agent that cannot do it.

`agents/agent_runtime.py` runs one Specialist attempt as a loop of model calls with native tool calls (`core/ollama_native.py`). It counts tool rounds and time against the Task's budget, tracks progress (`agents/progress.py`), stops early when stuck, continues once from a checkpoint when progress is still being made, and tells the next attempt what to do in terms of the tools it actually has. Tool calls written as text are recovered when they parse; otherwise the attempt is told to use native calls. QA has fewer rounds (8 by default) and a forced verdict at the end.

## Capabilities, tool groups and permissions

A **tool group** is a set of tools with a manifest (`backend/tools/manifests/*.json`): name and description in both languages, its permissions, its risk, and the Python modules or credentials it needs. The Tools page shows each group as ready, needs setup, or disabled.

| Group | Tools | Needs |
|---|---|---|
| File reading (baseline, always on) | `workspace_list`, `workspace_read`, `workspace_inspect_csv`, `workspace_find_latest_csv`, `read_document` | — |
| File writing | `workspace_write`, `workspace_create_directory`, `workspace_move`, `workspace_rename`, `workspace_copy` (no delete) | — |
| File export (always on) | `export_file`: Word, PDF, Excel, CSV, PowerPoint, Markdown, HTML, text | python-docx, reportlab, openpyxl, python-pptx per format |
| Archives (always on) | `archive_extract`, `archive_create` | — |
| Excel | `excel_create_workbook`, `excel_inspect_workbook` | openpyxl |
| Python | `python_run`, `python_patch_run` (Project Tasks only) | approved libraries |
| Database query / changes | `sqlite_query`, `export_tables_to_excel` / `sqlite_modify`, `import_file_to_database` | — |
| PDF | `pdf_read_text`, `pdf_extract_tables` | pypdf, pdfplumber |
| OCR | `ocr_extract_text`, `image_describe` | macOS Apple Vision |
| Images | `image_inspect`, `image_convert` | Pillow (HEIC via pillow-heif or macOS `sips`) |
| Web search | `web_search` | a SerpApi key |

A **capability** is what is assigned to an Agent; it grants the permissions of one or more tool groups (`backend/capability_catalog.py`). Owners can also grant single tools directly and deny tools explicitly:

```text
effective tools = (capability grants ∪ direct grants) − explicit denials − tools of groups that are disabled or not set up
```

The backend registers only the effective tools for each call, and every tool enforces its own path, database and size limits. A role prompt or an environment fact never grants access. Custom HTTPS API tools can be added on the Tools page; their keys are stored in `~/AgentWorkspace/.agent_state/secrets.json`, outside the repository.

The Main Agent's own tools on a chat turn: read-only database and chat-history tools, `export_file`, and — once the chat has files — `read_document`, the ZIP tools and the image tools; project, planning and delegation tools when the turn is about a project; web search and API tools on tool-query turns.

## Where files may be read and written

`backend/tools/file_access.py` gives each call one **file scope**: the areas it may read, named with a prefix the model sees, and where its new files go.

| Scope | Readable areas | New files go to |
|---|---|---|
| Main Agent in a Chat | `chat_attachments/` (uploads), `chat-files/` (the Chat's workspace) | `chat-files/outputs/` with a Download button; unpacked archives to `chat-files/inputs/` |
| Specialist delegated from a Chat | the same, then its usual file root | the same |
| Specialist in a Project Task | `artifacts/` (the Project's artifacts folder), then its usual file root | `artifacts/`; unpacked archives to `artifacts/extracted/` |

Nothing outside the areas can be named; paths with `..` or links out are refused.

## Python sandbox and libraries

`python_run` executes the Specialist's script with the Project's artifacts folder as working directory and a time limit (`LOCAL_AGENT_PYTHON_RUN_TIMEOUT`). `tools/python_sandbox.py` confines it to the folders the system already lets Agents use: writes only to the Project's folder, a private temp folder and the authorised project folder when writing is on; reads in AgentWorkspace and the authorised folder; never the app's own state, hidden or dependency folders, or starting other programs. It works in two layers, an audit hook inside Python on every platform and an OS sandbox profile on macOS (`LOCAL_AGENT_PYTHON_SANDBOX=off` disables it). It is still not a full isolation boundary: run it only on your own machine. Libraries come from an approved list (Tools → Python → Libraries): analysis (pandas, numpy, scipy, statsmodels, scikit-learn, matplotlib) and documents (pypdf, pdfplumber, pypdfium2, python-docx, reportlab, python-pptx, pillow-heif). Agents can request a missing approved library; the user installs it with one click.
