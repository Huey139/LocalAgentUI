# Configuration (V2.8.8)

LocalAgentUI reads optional environment variables from a `.env` file in the repository root. Start from `.env.example`:

```bash
cp .env.example .env
```

Restart the backend after changing environment variables.

## 1. Environment variables

| Variable | Default | Description |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Ollama OpenAI-compatible API base URL |
| `OLLAMA_MODEL` | `qwen3:1.7b` | Default model used when an Agent has no explicit model selection |
| `LOCAL_AGENT_DB_PATH` | `<repo>/data/local_agent.db` | SQLite database file path |
| `AGENT_WORKSPACE` | `~/AgentWorkspace` | Root for Agent state, configuration and workspace access |
| `SERPAPI_API_KEY` | empty | Optional SerpApi key for web search |

Example `.env`:

```dotenv
OLLAMA_BASE_URL=http://localhost:11434/v1
OLLAMA_MODEL=qwen3:1.7b
LOCAL_AGENT_DB_PATH=./data/local_agent.db
AGENT_WORKSPACE=~/AgentWorkspace
# SERPAPI_API_KEY=replace_with_your_own_key
```

`LOCAL_AGENT_DB_PATH` and `AGENT_WORKSPACE` accept local filesystem paths. Use writable locations and keep personal data outside version control.

## 2. Ollama model and runtime context settings

Ollama must be running and the selected model must be installed locally. Settings and Agent Management discover installed Ollama models. Download a model with:

```bash
ollama pull <model-name>
ollama list
```

`OLLAMA_MODEL` is the fallback model. Per-Agent model assignments may override it.

V2.8.8 also stores runtime configuration per model in the local Agent state directory. The Settings UI exposes these values:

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

- **Built-in tools** — tool groups that ship with the app (files, Excel, Python, database, web search; PDF and OCR are planned). You can enable or disable a group, pick its provider, change its settings and the description the model reads, and run a test.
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

`python_run` uses the backend's own Python (the project `.venv`), which starts with the standard library and `openpyxl` only. Tools → Built-in tools → Python → **Libraries** shows the approved list — data analysis (pandas, numpy, scipy, statsmodels, scikit-learn, matplotlib) and documents (pypdf, pdfplumber, python-docx, reportlab) — with the installed version of each, and installs missing ones with one click. You can add other packages to the list there; check the spelling, because `pip install` runs code from the internet.

Agents can only *request* packages from that list (the `request_python_packages` tool). By default you approve each request with the Install button in the chat or on the Tool page; with "Let Agents install listed libraries without asking" switched on, the system installs listed packages straight away. Nothing outside the list is ever installed by an Agent.

To install the same set by hand:

```bash
.venv/bin/python -m pip install -r requirements-analysis.txt
``` Requests about weather, news, exchange rates, prices or "today" give the Main Agent the search tool automatically; Specialists get it through the Web Search Capability.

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
