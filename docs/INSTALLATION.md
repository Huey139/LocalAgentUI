# Installation

macOS (Apple Silicon) is the platform LocalAgentUI is developed and tested on. Windows and Linux are untested.

## 1. Requirements

| Component | Version | Used for |
|---|---|---|
| macOS | a current release | the start/stop scripts, OCR (Apple Vision), the Python sandbox profile |
| Python | 3.10 or newer (3.13 is what development uses) | the backend; the start script makes its own `.venv` |
| Node.js and npm | Node 20.19+ or 22.13+ | the frontend (Vite) |
| Ollama | a current release | every model call |
| Git | any | getting and updating the code |

Memory: a 4B model needs about 4–5 GB; on an 8 GB Mac close other large applications while a project runs. SQLite comes with Python.

## 2. Get the code and a model

```bash
git clone https://github.com/Huey139/LocalAgentUI.git
cd LocalAgentUI
ollama pull qwen3.5:4b
```

A 4B model plans clearly better than 1.7B (`qwen3:1.7b` works for chat and small jobs). Image description needs a model that accepts images; `qwen3.5:4b` does. Each Agent's model is chosen on the Agents page; the model must already be installed in Ollama.

## 3. Start

```bash
chmod +x START_LOCAL_AGENT.command STOP_LOCAL_AGENT.command
./START_LOCAL_AGENT.command
```

You can also double-click the `.command` files in Finder. The start script:

- creates `.venv` in the repository on the first run and installs `backend/requirements.txt` into it again whenever that file changes (FastAPI, Uvicorn, httpx, openpyxl, and on macOS `pyobjc-framework-Vision` for OCR);
- installs the frontend packages on the first run;
- starts the backend on `127.0.0.1:8000` and the frontend on `127.0.0.1:5173`, waits until both answer, checks that Ollama is reachable and opens the browser;
- prints its messages in the language chosen in Settings → Language.

Stop with `./STOP_LOCAL_AGENT.command`; Ollama keeps running.

| Address | |
|---|---|
| <http://127.0.0.1:5173> | the app |
| <http://127.0.0.1:8000/docs> | the API's interactive documentation |

## 4. Optional libraries

Data analysis, charts and files in and out need extra libraries. Install them from the app (Tools → Built-in tools → Python → Libraries, one click per bundle) or all at once:

```bash
.venv/bin/python -m pip install -r requirements-analysis.txt
```

| Library | Needed for |
|---|---|
| pandas, numpy, scipy, statsmodels, scikit-learn, matplotlib | analysis, regression, forecasting, charts in `python_run` |
| python-docx | Word export and reading |
| reportlab | PDF export and reports |
| python-pptx | PowerPoint export and reading |
| pypdf, pdfplumber, pypdfium2 | reading PDFs, tables in PDFs, scanned pages for OCR |
| Pillow (comes with matplotlib) | the Images tool group |
| pillow-heif (optional) | HEIC photos; without it macOS's `sips` is used |

The Tools page shows which tool groups are ready and what each one still needs.

## 5. Manual start (without the script)

Backend, from the repository root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
.venv/bin/python -m backend.run
```

Frontend, in a second terminal:

```bash
cd frontend
npm ci
npm run dev
```

Logging options are environment variables read by the backend; their defaults and meaning are in [Configuration](CONFIGURATION.md).

## 6. First start

On the first start the backend creates `data/local_agent.db` and applies the database migrations; on later starts it applies any new ones. Files go to `~/AgentWorkspace` (change it with `AGENT_WORKSPACE`). Most people need no `.env`; to change the Ollama address, the default model or the workspace folder, copy `.env.example` to `.env`. Web search keys go on the Tool page (Tools → Keys & connections), not in files.

## 7. Check that it works

- The app opens at <http://127.0.0.1:5173> and the sidebar shows the version.
- `curl http://localhost:11434/api/tags` lists your models, and the Agents page shows them as installed.
- A chat message gets an answer.

Problems: [Troubleshooting](TROUBLESHOOTING.md).
