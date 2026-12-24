# Changelog

LocalAgentUI uses four-part versions `A.B.C.D`:

- **B** — a major change in how the system works (each `## 2.B` section below);
- **C** — a new feature or requirement (each `### 2.B.C` entry);
- **D** — bug fixes on top of that feature, merged into the feature entry as one line each.

The full, unmerged notes for every version up to 2.22.7.2 (including the test notes and the reasoning behind each fix) are kept in [docs/releases/archive/CHANGELOG_DETAILED_2.6-2.22.md](docs/releases/archive/CHANGELOG_DETAILED_2.6-2.22.md).


## 2.22 — Task contracts and a step-by-step planner; project start that understands the request; progress-based time limits; input-file checks; answers grounded in project results; English by default; OCR and images; files in any common format, in and out; ZIP archives; one interface language; image files

### 2.22.12 — Image files: inspect, convert, resize and compress (2.22.12.0 – 2.22.12.1)

#### Why
- The Images tool group had been "planned" since 2.20. Photos from a phone (HEIC, stored rotated), large screenshots for a report and charts of mixed formats could only be handled with `python_run`, which a Chat delegation does not have.

#### Added
- **`image_inspect(path)`** (`backend/tools/image_tools.py`): format, width and height, megapixels, file size, colour mode, transparency, frames, DPI, colour profile, whether a photo is stored rotated (EXIF orientation), and camera and date taken. Read-only; QA may use it.
- **`image_convert(paths, format?, max_width?, max_height?, quality?, filename?)`**: one or up to 50 images to PNG, JPEG, WebP, TIFF, BMP or GIF. Images are scaled down to fit (never enlarged), photos are turned upright from their EXIF orientation first, transparency becomes white for JPEG/BMP, colour profiles are kept where the format carries them, JPEG/WebP quality defaults to 85. Without a format HEIC becomes JPEG and other images keep theirs. Every output is opened again before it is reported; results get Download buttons in a Chat and go to the artifacts directory in a Project Task.
- HEIC/HEIF (iPhone photos) is read with `pillow-heif` when installed (now on the approved list, optional) and otherwise with macOS's own `sips`.
- The Images group needs only Pillow (already installed with the analysis libraries). The Main Agent has the tools once a Chat has files; the Image processing Capability is granted once to Data Analyst, Excel Specialist, Research Agent and File Manager (removable on the Agents page). No tool group is "planned" any more.

#### Follow-up patches
- **2.22.12.1** — documentation rewritten for the current code before the GitHub release: new architecture documents in `docs/architecture/` (overview, project execution, Agents and tools, prompt architecture, context and files, database); Installation, Configuration (every environment variable), Troubleshooting, Agent configuration, the interface language standard, Roadmap, Security and both READMEs updated; earlier design documents moved to `docs/releases/archive/superseded/` with a note naming what replaced them. `requirements-analysis.txt` gains `python-pptx` (and lists `pillow-heif` as optional). The Prompts page measured prompts against a fixed `qwen3.5:4b` context window; it now uses the Main Agent's model, as the chat page does.

### 2.22.11 — One language on every screen: interface, system messages and model output follow Settings → Language (2.22.11.0 – 2.22.11.4)

#### Why
- With Chinese selected, screens still mixed the two languages: about 600 interface labels were fixed English ("Generated files", "Loading conversation…", "PROJECT OBJECTIVE", the Execution and Agents pages); backend error messages (187 distinct ones) were English; the activity line under a reply read "执行记录File written: …"; raw values such as `not_started`, `high` or `validated` were shown as they are; failure reasons ("Specialist reached the configured 12-round tool-call limit…") appeared inside Chinese notices.
- Project names, objectives, requirement checklists, the plan and Task briefs were always written in English (`LOCAL_AGENT_PROJECT_TEXT_LANGUAGE` defaulted to `en`), so Chinese notices wrapped English Task names.

#### Changed
- **Interface**: every label, button, placeholder, confirmation and error message of the Chat, Projects, Execution, Team, Project Prompt, Knowledge, Workspace, Agents, Tools, Prompts and Settings pages goes through `tx()`. Statuses, priorities and review states use `enumText()`, project status labels `statusText()` (`frontend/src/i18n.js`); built-in chat categories and Agent categories are translated for display only (stored values do not change, so filters and moves keep working). Proper nouns stay as they are: Local Agent, Main Agent, Specialist, QA Agent, Ollama, P2/P4/P5, tool and model names, environment variables.
- **Backend messages**: a message catalogue (`backend/core/messages.py`) translates English messages at the boundary, as gettext does: every HTTP error the interface shows, the activity lines under a reply (with new lines for `read_document` and the ZIP tools), runtime failure reasons inside project notices and on the Execution page (sentence by sentence, so a known reason followed by other detail is still translated). Messages not in the catalogue are shown as written; values inside messages are kept.
- Chat replies the backend writes itself (approval and team-planning results, search results, file-change summaries) follow the setting.
- **Models**: the output-language rule now says not to mix languages: apart from proper nouns, product, model, Agent and tool names, code and quoted source content, every sentence, heading and label the model writes is in the interface language. Source content still keeps its own language (2.22.9.2).
- **Project text** (name, objective, checklist, plan, Task names and briefs) follows Settings → Language. `LOCAL_AGENT_PROJECT_TEXT_LANGUAGE=en` keeps everything in English as before; `user` keeps the language the user writes in. In English the prompts are unchanged.

#### Follow-up patches
- **2.22.11.1** — a review of what 2.22.11.0 missed: the Workspace page's "Copied …" / "Deleted …" notices were English; a validation error (HTTP 422, whose detail is a list) showed as "[object Object]" (now "Invalid request: <fields>"); Agent cards without a description listed raw capability IDs such as `data_analysis` (now the capability names in the interface language); the start and stop scripts printed Chinese only (they now follow the same setting, through `scripts/ui_language.sh`). Checked and left as they are: all 187 backend error messages are in the catalogue; card buttons and execution notices already choose by language; Agent names (Data Analyst, Excel Specialist…) are kept as names
- **2.22.11.2** — the Workspace page listed Project folders by their ids (`workspaces/0de94ba5-…`), which matched no Project anyone could recognise. The folders keep their names (execution, deliverable paths and history use them); `/api/files` now adds each Project's name, status and creation time, and the page shows "Project name · status · date" (with a short id when several Projects share a name, the full id in the tooltip), newest first. `chat_attachments`, `workspaces` and a Project's `artifacts` are shown as Chat attachments, Project files and Deliverables; a folder of no Project is marked "No project". Project folders and these system folders can no longer be renamed or deleted from the page, which would have cut a Project off from its files
- **2.22.11.3** — the Context panel of many Project chats showed "—" for every layer. It showed only what the last model call had recorded, and every turn cleared that record first, so a chat whose recent turns were system notices or buttons (Continue execution, confirming a project, "Nothing can run yet") had no numbers although its Project prompt, history and summary have a real size. New `GET /api/chats/{id}/context-size` works out the context the next request would carry (the same prompt layers as an ordinary turn, the stored summary, no model call); both Context panels and the header badge use it when there is no record. The "Ollama local" label in the Project header, which said nothing useful, is removed
- **2.22.11.4** — 2.22.11.3 did not work in the app: its endpoint used the path `/api/chats/{id}/context`, which the business-context API had already registered, so the panel received that API's answer and still showed "—". The endpoint is now `/api/chats/{id}/context-size`, and its tests go through HTTP routing instead of calling the function. A Project chat's snapshot includes the Project prompt (P4), checked with an active P4

### 2.22.10 — Reading Word, Excel, PowerPoint and ZIP; ZIP archives in and out; long files read in parts (2.22.10.0)

#### Why
- Output was fixed in 2.22.9, input was not: an attached Word, Excel or PowerPoint file, or a ZIP, was stored and never read. Only plain text and images/PDFs (OCR) reached the model.
- Long attachments were cut without a word: text at 12,000 characters, OCR text at 14,000, PDFs after 20 pages. The model answered from part of a file as if it were all of it.
- The Archives tool group had been "planned" since 2.20, and a Project's many deliverables could only be downloaded one by one.

#### Added
- **Reader table** (`backend/tools/attachment_readers.py`), the input side of `export_file`: Word (headings, lists, tables in order), Excel (every sheet as a table, up to 5,000 rows each, with the rest named), PowerPoint (slide by slide, tables and notes), PDF and images (text layer or OCR), CSV/TSV, web pages, text and source files (UTF-8 or GBK). A new type is one more reader.
- **One rule for long content**: all attached files share a budget (30,000 characters, 3,000–12,000 per file); each shows an overview line ("Excel workbook, 2 sheets: Sales (1,204 rows × 6 columns)…") and its beginning, says what is not shown, and how to read it.
- **`read_document(path, part?, pages?)`** for every Agent: any of these types as text, in parts of about 8,000 characters (`next` names the following call); `pages` reads later PDF pages. The Main Agent has it once a Chat has files; Specialists always (QA included).
- **ZIP archives** (`backend/tools/archive_tools.py`; the Archives group is no longer "planned" and cannot be disabled):
  - an attached ZIP is unpacked automatically into the Chat's workspace (`chat-files/inputs/<name>-<hash>/`), listed, and the first readable files are previewed;
  - `archive_extract(path)` unpacks a ZIP on request (Project Tasks: into `artifacts/extracted/`); archives inside stay packed until asked;
  - `archive_create(filename, files?)` packs the named files or folders, or everything made so far in the Chat / Project Task, into a ZIP with a Download button (Project: in the artifacts directory); the ZIP is tested after writing and stores names as UTF-8;
  - unpacking refuses paths that leave the folder (`../`, absolute, drive letters), skips links, password-protected entries, `__MACOSX`, `._*` and `.DS_Store`, stops zip bombs (2,000 files, 500 MB total, 200 MB per file, compression ratio 200, counted while writing), decodes names stored as GBK or UTF-8 without the flag, and keeps names that differ only in case apart.
  - File management, Excel processing and Python execution include the ZIP tools; Archive management can still be assigned on its own; QA never gets them.
- **Download all (ZIP)** for a Project: a button on the Project overview and in the completion message; `GET /api/v1/projects/{id}/artifacts.zip` packs the artifacts directory (hidden files and unpacked inputs left out).

#### Changed
- A Chat keeps one temporary workspace across turns (`chat-files/`: `outputs/` for files to download, `inputs/` for unpacked archives), so "zip everything you made" includes files of earlier turns. Files export_file wrote before stay where they are.
- OCR text in a turn says when it was cut and when pages past the 20-page limit were not read, with the read_document call that reads them.
- Agents see paths with an area prefix (`chat_attachments/…`, `chat-files/…`, `artifacts/…`) and nothing outside those areas can be named (`backend/tools/file_access.py`).

### 2.22.9 — Files in any common format, from a Chat or a Project Task (2.22.9.0 – 2.22.9.2)

#### Why
- In the 2026-12-21 OCR test, "turn these three images into Excel" produced nothing in 20 minutes. The Main Agent had no Excel tool; the Excel Specialist it delegated to had no write tool either, because `excel_create_workbook` and `python_run` register only inside a Project. It ran 12 rounds, and the failure hint told it to "write one complete python_run script", a tool it did not have. The delegate tool had advertised `excel_create_workbook, python_run` for that Specialist.
- 2.22.8.1 had added `export_document` for Word and Markdown only, offered only when a regex found words like "Word" or "导出" in the message. The next request for a PDF or a PowerPoint would have failed the same way. Adding one tool per format does not scale.

#### Added
- **`export_file`** (`backend/tools/file_export.py`), one tool for every common format: Word, PDF, Excel, CSV, PowerPoint, Markdown, HTML and plain text. The model gives the content in one of three shapes (document = Markdown, sheets = `[{name, headers, rows}]`, slides = `[{title, bullets, table?, notes?}]`) and names the format; a renderer table makes the file. Any shape goes to any format: a document's `| tables |` become Excel sheets, its headings become slides, sheets become tables in Word or PDF. A new format is one more renderer.
- Every file is opened again before success is reported (Word paragraphs, PDF pages, Excel sheets and rows, CSV rows, slide count). Files are built in a staging folder and moved into place only after the check.
- PDF uses ReportLab with the built-in STSong-Light font when the text has Chinese; tables get a header row and wrap. Excel gets a styled header, frozen first row, filters and column widths; numbers written as text ("1,299.50") become numbers while codes ("0021", "+64…", "7.5mil") stay text. CSV writes one file per sheet, UTF-8 with BOM so Excel shows Chinese.
- **File export** tool group (cannot be disabled). File management, Excel processing and Python execution grant it; QA never gets it.
- python-pptx is on the approved library list (Documents bundle). A format whose library is missing returns which package to install and which formats work now.

#### Changed
- The Main Agent has `export_file` on every Chat turn (it was offered only when a regex saw a document word). The model chooses the format; when the user names exactly one format, that one wins. The "make the file now, do not ask" nudge still uses the request's wording, but no longer decides whether the tool exists.
- A Specialist delegated from a Chat gets `export_file` writing into the Chat's temporary workspace; in a Project Task it writes to the Project's artifacts directory. Files written by a delegated Specialist now get Download buttons in the reply, and the Main Agent is told which files it wrote.
- The delegate tool lists the tools each Specialist really has in that scope (outside a Project: no `excel_create_workbook`, `excel_inspect_workbook` or `python_run`).
- The hint after a Specialist runs out of rounds or gets stuck names only tools it has (`python_run`, else `export_file`, else none).
- `export_document` is replaced by `export_file`; `document_export.py` keeps the Markdown-to-Word converter.

#### Follow-up patches
- **2.22.9.1** — "识别一下，然后转成PDF和excel" produced one .md file: a named format won only when the user named exactly one, so with two the model chose (md) and called once. Now every format the user names is made from the same content in that one call (the model may also pass several, "pdf,xlsx"); "不要 PDF" / "not pdf" does not count as asking; a format whose library is missing is skipped with what to install while the others are still made
- **2.22.9.2** — "转成word格式" on English OCR text produced a Chinese Word document, and a later export of the same text was English: the output-language rule said "write all text meant for the user" in the interface language, which covered files made from the user's material too. Now only the model's own words follow the interface language; content taken from a source (attachments, OCR text, documents, tables, web pages, data) is shown, quoted and written to files in its own language, and translated only when the user asks for a translation or names the output language. The same rule is in the export_file description, the attachment note and the image-description prompt (text in an image is quoted as it is)

### 2.22.8 — OCR, image description and translation; the system makes three checks itself; tests stay out of the real workspace (2.22.8.0 – 2.22.8.1)

#### Why
- Users attach screenshots, spec sheets and scans. The Chat refused them as "not supported as text context", and no Agent could read an image. The OCR tool group had been listed as "planned" since 2.20.
- Three checks agreed in the 2026-12-21 handoff still depended on the model remembering them: in the last project only 2 of 6 Tasks called `propose_acceptance`; the coffee project 3 report showed monthly sales (¥5,846.67 for 2024-11) that match no data file (monthly_sales.csv has 2,701.07) and nobody noticed; final QA passed requirements with a one-line note.
- Every test run left project folders in the real `~/AgentWorkspace/.agent_state/project_prompts` (1,199 by 2026-12-21) and could write to the real agent configuration.

#### Added
- **OCR tool group** (`backend/tools/ocr_tools.py`): Apple Vision, part of macOS, through `pyobjc-framework-Vision` (macOS only; elsewhere "Needs setup"). Two recognition passes are merged: English first (Latin text, digits and punctuation come out right) and Simplified Chinese, whose lines replace the English ones only where they contain Chinese. Boxes are grouped into rows in reading order; table columns far apart are joined with ` | ` ("Thickness | 7.5mil"). Scanned PDF pages are rendered with pypdfium2; pages with a text layer are read directly. At most 20 pages; images over 4000 px are scaled down. Results are cached by file content in `.agent_state/ocr/`. About 1 s per page.
- Tools `ocr_extract_text(path, pages?)` and `image_describe(path, question?)`. The second sends the image to the Agent's own model (qwen3.5:4b supports images; about 50 s) and says the answer is the model's reading, not recognised text. Tables and translation use the existing tools (python_run, Excel, file writing).
- **OCR Capability** can be assigned. Data Analyst, Excel Specialist, Research Agent and QA Agent get it by default; an existing installation gets it once on upgrade (`__granted_defaults__`), and removing it on the Agents page is kept.
- **Chat attachments**: images and PDFs go into the turn as their recognised text (recognised when uploaded, so the first question is answered at once). With fewer than 30 characters of text the image is treated as a photo and the model describes it. The Main Agent replies with a summary of 3-5 sentences and offers a table, a translation or particular values. Numbers in that summary must appear in the recognised text (`answer_grounding`, one rewrite, then flagged).
- `pdf_read_text` on a page with no text layer points to `ocr_extract_text`. pypdfium2 is on the approved Python library list.

#### Changed — checks the system makes itself (`backend/orchestration/completion_checks.py`)
- **Acceptance before the work**: a Task that starts with no acceptance criteria gets 2-5 drafted by the system in one call without tools, from the Task and the code-computed facts of its input files, validated like `propose_acceptance` (which can still replace them; `acceptance_source` says who wrote them). A failed or empty draft never blocks: the Specialist is asked to propose them as before.
- **Report numbers checked against the data**: for each report deliverable (PDF, HTML, Markdown, Word), numbers that appear in no data file of the Project (CSV, Excel, JSON, text, plus the code-computed facts) are listed for QA as `report_numbers_not_in_data`; QA must account for each. A warning for now, per the design principle that new rules warn before they block.
- **Final acceptance cites evidence**: in the final QA Task, every requirement passed must name `evidence_file` and `location`. A pass with none, or with a file that does not exist, is not accepted: the check runs again (the deliverable is not sent back for rework).

#### Fixed
- Tests and evals use a temporary workspace and database (`AGENT_WORKSPACE`, `LOCAL_AGENT_DB_PATH` set before any backend import); a full run leaves nothing in `~/AgentWorkspace` or `data/`. The folders earlier runs left behind are not deleted automatically.

#### Follow-up patches
- **2.22.8.1** — in Chat, "turn these images into Word" did nothing: a follow-up turn lost the attachments (they now stay for three turns, until others are attached), a delegated Specialist got neither the files nor their text (it now gets their content), the Main Agent said "assigned, will deliver later" after the Specialist had already given up (a finished delegation now says nothing is pending), and a Chat could not write a document at all (new Main Agent tool `export_document`: Markdown to .docx or .md, shown with a Download button; the format the user names wins)
- **2.22.8.1** — cancelled Tasks counted in Overview progress and the Projects list, shown in Execution (now behind "Show N cancelled Tasks"), and listed on the Team page; Team's Assigned Tasks column showed task IDs (now names with status, one per line)

### 2.22.7 — English by default; answers about results say what was not computed; models must be judgeable (2.22.7.0 – 2.22.7.2)

#### Why
- Asked for the R² and MSE of a linear regression and a random forest, the Main Agent (2.22.6.0) read the right files, found neither metric, and answered under the heading "R², MSE results" with other numbers, some invented ("1576 yuan per order" was the row count, "23 months" was 24). The search had also matched the requirement code "R2" in the planning notes. A 4B model does not reliably say "not found"; telling it to in a prompt was not enough.
- The random forest was delivered with no accuracy measure at all, and with t as its only feature it cannot extrapolate a trend: nobody noticed, because no step asked whether the result could be judged.
- Replies came out in Chinese while notices were in English: with no language known, the language of the message decided some text and the project's name decided other text.

#### Changed
- **Language**: Settings → Language decides, English is the default. "Follow system" uses the language the browser reported (or the backend locale). The language of a message or a project name no longer switches it. Model-facing tool errors that were Chinese are English.
- **find_project_results** gives a verdict per term asked: `found` (with file and line) and `not_found`. Planning notes (.planning/) are not searched; terms match whole words only; common metric names are recognised under their aliases (R² / r2_score / R-squared / coefficient of determination, MSE / mean_squared_error, RMSE, MAE, MAPE, accuracy, F1, AUC, p-value …); requirement codes like "(R2)" or "R1, R2, R3" are not taken for R². A term found only in scripts is reported as "no saved value". When something is missing, the result says so first and forbids giving other numbers in its place.
- **Number check on answers** (`answer_grounding`): in a Project chat turn that read the Project's files, every number in the answer must appear in the tool results or the user's message (rounding, percentages, and differences or ratios of shown values allowed; small integers skipped). Otherwise the answer is rewritten once without tools; numbers still unsupported are flagged at the end, in the configured language.
- **Models must be judgeable**: when a Task produces a model or forecast, its acceptance statements must say how accuracy is measured, on data it was not fitted on, and how compared models are scored alike. Modelling Tasks get a one-page method card (`backend/prompts/reference/model_evaluation.md`, each rule tied to the scikit-learn or statsmodels documentation: metrics, time-ordered splits, split-before-preprocessing, trees cannot extrapolate, seeds, OLS results). QA reads the same card and fails a model or forecast delivered with no accuracy measure on unseen data, saying what to add.
- **Python documentation**: when python_run fails on a wrong argument or attribute, or a library warns that something is deprecated, the result carries the signature and parameters of the function involved, read from the installed version (about 1,500 characters at most). New Specialist tool `lookup_python_api(name)` returns the same; a misspelt name returns the closest existing names.

#### Follow-up patches
- **2.22.7.1** — "Cancel" while editing the checklist discarded the whole project draft
- **2.22.7.2** — the data-cleaning Task waited for the driver analysis

### 2.22.6 — Questions about a Project's results are answered from its files

#### Why
In the Project chat the user asked for the R² and MSE of the linear regression and the random forest. The Main Agent had no tool that reads the Project's deliverables (list/read_project_file read the app's own source tree), so it searched chat history again and again: 16 rounds, 34 minutes, then "This turn reached the tool-call limit … Last completed operation: Project operation failed: ." The answer should have been: here are the values (from file X), or: they were not computed, shall I compute them?

#### Added
- Main Agent tools `find_project_results(terms)` (search the Project's CSV/JSON/Markdown/text/HTML/script files for the terms; tables whose header matches come with their first rows; no match = not computed) and `read_project_deliverable(file)` (a CSV/XLSX as columns and first rows, text up to 8000 characters; only files in the Project folder). Both read-only, bound to the Chat's Project.
- Every turn in a Project chat lists the Project's result files (Task, status, QA, files, whether written) with the answer policy: answer from these files and name the file; if a value is not there, say it was not computed and ask whether to compute it; do not start or change Tasks to answer a question; do not search chat history for results.

#### Fixed
- A turn that runs out of rounds now makes one last call without tools and answers from what the tools returned (or says what was not found), instead of only "reached the tool-call limit".
- Two refused tool calls in a row (a repeat, a tool that already failed twice, over budget) end the loop the same way; each one used to cost a full inference.
- The "Last completed operation" line is left out when it has no content ("Project operation failed: .").
- The Main Agent's create_project_task_plan schema no longer requires checks (acceptance checks are agreed when a Task starts, since 2.22.5.0).

### 2.22.5 — Planning decides what is delivered; "done" is agreed when the data is known (2.22.5.0 – 2.22.5.4)

#### Why
2.22.4.x kept tightening the planner for one project: every plan was refused because the 4B model could not write acceptance checks with exact files, columns and ranges at planning time, before anyone had looked at the data. The published practice points the other way: Anthropic's planner specifies deliverables and leaves technical details to the agents ("errors in the spec would cascade"), agrees on "done" right before each piece of work, judges the outcome, and prefers heuristics to rigid rules; OpenAI adds guardrails from observed failures and hands over to a human after repeated failure. 2.22.4.3 (per-type check schemas) is withdrawn and not needed.

#### Changed
- **Planner**: think (prose) → interface (Tasks, dependencies, files) → one short brief per Task (goal, description, suggested approach, expected contents of each output, key choices, out of scope, done when). No checks, no rewrite rounds. A brief that fails or comes back empty never blocks: the interface summary stands in. The thinking prompt asks for heuristics, not exact technical details.
- **Plan rules** (`task_spec.PLAN_RULES`): every rule has a name, `blocking`, `scope` (universal / data / modelling / report) and `origin` (the failure that added it). Only universal rules that make a plan impossible to run block it: a Task with no output, an input nobody provides, an input said to come from a Task that does not write it. The others (vague method, vague output contents, no data check, no result check for a model, missing seed, wrong tool for a report, counts that do not match the data, checks the system cannot run) become `planning_notes` on the Task; unrunnable checks are dropped. New rules start as notes.
- **Agree on done** (`propose_acceptance` tool): after reading its inputs and before the work, the Specialist states 2-5 plain acceptance criteria and may add catalogue checks. The system validates them against the real files; any it cannot run are dropped with the reason (never blocking). Calling again replaces the earlier proposal. The checks run with the derived ones (`acceptance_checks`).
- **Specialist prompt**: the plan's method is a "suggested approach (adapt it when the real data calls for it)"; acceptance criteria and plan-review notes are shown; the catalogue comes with the "agree on done" step.
- **QA** judges the outcome too: task_goal, acceptance_criteria (and whether they were strong enough), planning_notes. Missing structured checks are not a fail by themselves.
- The Main Agent planning prompt no longer asks for checks.

#### Follow-up patches
- **2.22.5.1** — a column called "A" was required, and the Specialist added one to pass
- **2.22.5.2** — "重新执行 task1" in chat was refused
- **2.22.5.3** — one Ollama hiccup failed the whole turn with a raw HTTP error
- **2.22.5.4** — work done before an Ollama crash was called "missing"; Chinese and English mixed in one notice

### 2.22.4 — Task planning in steps: think → interface → one contract per Task → system check (2.22.4.0 – 2.22.4.2)

#### Why
Planning "咖啡连锁店销售分析与下月预测2" ran 30 minutes and ended with no Tasks, and "重新规划" did the same in 18 minutes. The Main Agent had to write the whole plan (≈4,000 tokens of JSON for six Tasks with full contracts) in one reply: the round with Thinking produced nothing, a missing JSON comma threw the whole plan away, a valid plan was refused for problems in three Tasks and had to be rewritten in full, and every retry appended the failed plan to the conversation until the 26,624-token context left 424 tokens for the answer.

#### New: backend/services/planner.py
1. **Think** (Thinking on, prose, its own 12,000-token budget): the plan in plain English — the Tasks, what each reads and writes (with columns), the method and the choices that change the numbers, how each is checked, which requirements it delivers. An empty reply is asked again with Thinking kept.
2. **Interface** (JSON schema): the Tasks' keys, names, dependencies, input files and output files with columns. Checked by code: unique keys and files, known dependencies, and every input is uploaded data or another Task's output; a problem is sent back once as a correction.
3. **Contracts** (JSON schema, one call per Task): each Task's contract is written from the same short context — the plan prose, the interface, the data facts, the check catalogue and the rules (result checks for modelling Tasks, outputs with contents, seeds for random methods, report_build for PDF/HTML). No Task sees another's contract, so the context does not grow and one Task's mistake does not spread.
4. **Check** (code): the plan is validated without saving (`project_api.plan_problems`); only Tasks with problems are written again, in fresh calls that carry just their problems, up to 3 rounds. Then the plan is saved through the same path as the Main Agent's tool and execution starts.
- The plan prose is kept in the project folder (`.planning/plan.md`).
- Used for a newly confirmed project and for "重新规划 / replan / plan the tasks" in a project chat (with no Tasks yet, or explicitly "重新…"). If no valid plan comes out, the reply says why and keeps the project; it no longer falls back to the one-reply plan.

#### Fixed
- A report Task that mentions a forecast was treated as a modelling Task and asked for a result check it cannot have; the rule now applies only to Tasks that write data files.
- Planning sees the data facts (rows, columns, months) of inputs confirmed on the project card.
- The plan-saving logic used by the Main Agent's tool is shared with the planner (`_persist_task_plan`).

#### Follow-up patches
- **2.22.4.1** — the test suite used the local Ollama and froze the machine
- **2.22.4.2** — every planned check was rejected, so the step planner could never finish

### 2.22.3 — Input files are found by name, checked, and confirmed before the project starts

#### Why
The user names files ("coffee_sales_2024-11_2026-10.csv"); the system only used files attached in the project's own chat. A file uploaded in an earlier chat (and listed in the resource registry under the same name) was not found, a second upload of the same file was stored as "… (2).csv" and copied into the project under that name, and nothing stopped a project from starting without its data — a Specialist could then invent the data.

#### Added (backend/services/input_resolver.py)
- **Lookup by name**, in order, stopping at the first place that has the file: this chat's attachments → the project's folder → every earlier upload → the resource registry → the workspace folders the user authorised (Settings › project folder, plus LOCAL_AGENT_INPUT_SEARCH_ROOTS). Hidden and tool folders are skipped; the walk is bounded.
- **Matching**: the exact name first ("name (2).csv" counts as the same name: the suffix is the system's own rename), then the same name in another letter case. A similar name is never used without the user's confirmation.
- **Content check**: size, rows, columns (CSV) or sheets (Excel), and a SHA-256 hash; copies with the same hash are one file.
- **Choice**: several different files with the name → the one attached in this chat wins; otherwise the card lists them and the user replies with a number ("1", "用第 2 个").

#### Project card and start
- The card has an **Input data / 输入数据** section: ✓ found (source, date, size, rows, columns), ? choose or confirm (numbered), ✗ not found — "please upload this file to this chat".
- **Confirm is blocked while any input is missing or undecided**: the reply says what to upload or choose and shows the card again. Uploading the file with a short note re-checks it at once ("收到文件，核对结果如下").
- Inputs come from three places: the files named as data in the request, the drafting call's new `inputs` field, and every file attached in the chat. An input is never listed as a deliverable. "生成 … 数据 raw_sales.csv" (data the project makes) is not mistaken for an input.
- **On confirm, each input is copied into the project folder under the user's file name**, registered and bound to the project as an input; planning and every Specialist read that exact file. Uploads stored as "x (2).csv" are also copied as "x.csv".

#### Uploads
- **The same file uploaded again is reused** (same name and same content hash) instead of creating "name (2).csv". A different file with the same name is still kept separately.
- The Main Agent's "latest CSV" tool is described as for "the latest CSV" only; when the user names a file it looks for that name.

### 2.22.2 — Project start: the Main Agent understands the request and every change (2.22.2.0 – 2.22.2.3)

#### Why
Starting "咖啡连锁店销售分析与下月预测2", the user asked to change R5 to use both linear regression and random forest, with the later tasks and outputs covering both. The card came back instantly with the sentence appended as R13, "Additional requirement: …" glued to the goal, R5, the report and the QA unchanged, and no new outputs. No model saw the message: while a draft was pending, every message went through a regex edit (`delete Rn`, `Rn → …`, else append). The first card had the same root cause: a keyword fast path copied the message as the goal, listed the project name as R1 and the input CSV as a deliverable.

#### Changed
- **A change to a pending draft goes to the Main Agent.** It sees the current draft and calls propose_project with the complete revised draft: the affected items are rewritten in place, and everything the change touches is updated (for the random forest: the forecast requirement, the outputs, the report and the QA). A question about the draft is answered without changing it.
- **The card shows what changed**: "本次修改 / Changes in this version" lists changed, added and removed requirements, deliverables and the name.
- **The first project request also goes to the Main Agent.** The keyword fast path is off by default (LOCAL_AGENT_QUICK_PROJECT_FAST_PATH=1 turns it back on).
- Deterministic handling is kept only where the meaning is exact: Confirm, Cancel, "no playbook", the checklist editor's full replacement, and a bare "删除 R3 / remove R3". "R5 改为 …" now goes to the Main Agent too, because a replacement can affect other items.
- **Fallbacks keep the flow from dead-ending**: if the model answers without a draft, a first request gets the keyword draft, and a change is added as a new item with a note on the card saying the model did not revise the draft (questions are left alone).
- **Input files are not deliverables**: a file the user supplies ("数据是附件 x.csv", "data is in …") or attaches is kept out of the deliverables, and stays out through later revisions. The tool description and the planning instructions say the same; the project name is not a requirement.
- Tests that relied on the instant keyword card keep it via a test fixture; new tests cover the default model-first flow with the exact random-forest conversation. Version is now 2.22.2.0.

#### Follow-up patches
- **2.22.2.1** — the project card was still the keyword draft (the model did not draft it)
- **2.22.2.2** — tests reached the real Ollama; start script gave up after 3 s; project text in English
- **2.22.2.3** — a change request was answered with a promise instead of a revised draft

### 2.22.1 — Progress decides, the clock is only a ceiling

#### Why
A fixed 30-minute limit judged every Specialist attempt the same way. Of 200 recorded jobs, 113 succeeded (median 6.8 min, 90% under 14.4 min, longest 27.7 min), while 39 (about 20%) ended on the time or round limit. Those were two different situations treated alike: coffee T5 kept switching PDF libraries and hitting the same missing module — stuck, it should have stopped early and changed approach; coffee T6 kept moving and had written its report, but the clock ran out — it should have been allowed to finish. A timeout also threw away everything the attempt had learned.

#### Stuck detection (new: backend/agents/progress.py)
- Every tool call of a Specialist attempt is recorded with its progress signals: a file in artifacts/ created or changed, run_task_checks with fewer failures (or all passing), a tool succeeding after an error. Reading files is information gathering and counts neither way.
- The attempt is **stopped early as stuck** when the same error comes back (a missing module twice, any other error three times — line numbers and tool names ignored), when five actions in a row fail with no progress, or when six actions in a row produce nothing new. The error says why and what to avoid; failure kind `stalled`.

#### Continue instead of restart
- When the round or time budget runs out **while the work is still moving** (progress among the last four actions), the system saves a checkpoint and continues the same attempt once with half the budget again. The model then sees the task, a checkpoint note (files read, files written, last script output, last check result, errors not to repeat, the next step) and what follows — not the old rounds, which also makes each round faster.
- If it runs out again, or ran out without progress, the attempt fails as `budget_exhausted` and its progress is saved. **The next attempt starts from it** ("PREVIOUS ATTEMPT RAN OUT OF BUDGET / GOT STUCK — files it wrote, its last checks, errors to avoid").
- 2.22.0.2's rule stays: files written and self-checked before the budget ran out are taken as the result.

#### Budgets follow the Task's size
- New contract field **effort**: small / medium / large. Medium uses the configured budget (12 rounds, 30 minutes by default); small gets two thirds, large one and a half times. The planner sets it; the task editor can change it.
- The time limit is now only a ceiling; stopping is decided by progress.

#### Recovery and interface
- The recovery table has rows for `stalled` (change the method using the reason given) and `budget_exhausted` (raise effort or split the Task); the recovery message classifies these failures.
- Task details show the effort, and the QA & Tests tab shows the last attempt's progress checkpoint: stuck reason, files written, errors.

### 2.22.0 — Refactor: Task contracts, system checks, QA as method review, failure kinds, evals (2.22.0.0 – 2.22.0.2)

#### Why
The coffee-chain project showed that "QA re-runs the work and compares numbers" is the wrong design: results legitimately vary, a small model's recompute script fails for its own reasons, and every such failure paused the project. This release follows the pattern used by Anthropic and OpenAI for agent systems: code controls the flow, each Task carries a contract agreed before it runs, the system checks what code can check, and the model reviews only what needs judgement. The coffee project is shelved; it is now an eval case.

#### Planning: every Task has a contract
- The specification fields are now goal, inputs, method, **pinned_choices** (every choice that changes the numbers: missing values, baselines, time range, filters, split, seed), outputs, out_of_scope, **checks**, **review_points** and **reproducibility** (exact / tolerance / stochastic).
- **checks are structured** and come from a fixed catalogue the system can run (file_exists, columns, row_count, image_count, column_range, value_between, column_between, sum_equals, formula_equals, value_appears_in, values_exclude, plausible_range, recompute_aggregate, recompute_trend, recompute_ols). The catalogue is in the planning tool description. Prose checks are kept as review points.
- Plan validation checks each planned check against the outputs, the readable files and the uploaded data's real column names. A Task that writes data (csv/xlsx/json) must have at least one check that proves its numbers; a model or forecast Task needs a result check; a stochastic Task must name its seed.
- Some checks are derived automatically: every output exists, columns listed in must_contain, "t from 1 to N", charts in report files.
- **key_numbers is removed**, with the model-written recompute script, its retries and its rules.

#### Execution: the Specialist checks its own work
- New tool **run_task_checks**: the Specialist runs its Task's contract on the files it wrote, sees expected vs actual for each failure, fixes and re-runs. The instruction asks it to do this before finishing.
- The Specialist sees how pandas will read each input CSV (column types, date columns and how to make calendar months).
- After every attempt **the system runs the contract (L1)**. A failed check is rework with the expected and actual values (failure kind deliverable_defect). A check the system could not run is recorded as unverified and never held against the work. Results are kept in the new table `sys_task_check_results`.

#### QA: review, not a re-run
- QA gets the contract check results, **the Specialist's script with line numbers**, the review points and the pinned choices. Its job is method review (raw data used? right grouping and time unit? baselines and pinned choices followed? forbidden fields?), the review points, the user's requirements and plausibility. It does not re-measure what the system checked.
- QA answers each review point **pass / fail / unknown**. A fail with evidence (a script line or value) is a defect; unknown, or a fail without evidence, changes nothing and stays visible.
- The evidence-grounding rules from 2.21.1.0 stay (a pass without opening the files, or with evidence not in any tool result, is not accepted).

#### Failure handling and guardrails
- Every QA review records a **failure kind**: deliverable_defect, qa_incomplete, system_fault (new column on `sys_task_quality_reviews`).
- If QA cannot reach a verdict twice and every planned contract check passed, the Task **passes on the system's checks**, marked "method review not done" (unverified) — no pause. Without passing checks the user decides, as before.
- **Resetting a Task to run again resets every Task downstream of it** that had already run (they used its old output). The result lists them (downstream_reset).
- After update_project_task and assign_task_agent the Main Agent gets the Task read back from the database (name, status, QA status, assignee) to confirm it changed the right Task.
- The recovery guide is a decision table by failure kind; the recovery message names the failure kind.

#### Interface
- Task details show fixed choices, contract checks (in the system's wording), review points and reproducibility; the QA & Tests tab shows the latest contract check table (pass / fail / unverified with expected and actual) and the failure kind of each review.
- The task editor edits fixed choices, contract checks (one JSON check per line; plain lines become review points), review points and reproducibility. The key-numbers field is gone.

#### Upgrade notes
- Migration v028 adds `sys_task_check_results` and `sys_task_quality_reviews.failure_kind`; it runs on start.
- Existing Tasks with key_numbers keep running; the field is ignored. Plans made from now on use structured checks.

#### Follow-up patches
- **2.22.0.1** — a PDF report with a chart could not be built (coffee T5 failed six times)
- **2.22.0.2** — the final QA Task failed although it wrote its report (coffee T6)

## 2.21 — Task specifications a Specialist can carry out; QA verdicts verified by the system

### 2.21.1 — QA correctness: the system checks QA's verdict instead of believing it (2.21.1.0 – 2.21.1.4)

#### Why
In the retail sales test project every Task "passed", but an independent check found: the forecast was 13,839 NZD instead of about 20,605 (time measured in days, not month index 1–22; R² does not notice), the PDF report had no chart although QA wrote "chart inserted", and a 4B QA thought a complete `pdf_read_text` result had been cut off. QA's words were taken as facts.

#### Added
- **Evidence is checked against QA's own tool results.** After every QA run the system reads QA's tool calls from the stored transcript. Every number, date and file name in an evidence line must appear in something QA actually received (tool results, system checks/facts, the requirements, the Task text); rounding and "约 2.06万" are allowed. A line that names something no tool returned is voided and listed under findings as "作废证据". A claim that a chart/image is present is checked against the image count measured by code.
- **A pass must be proven.** A pass is not accepted (the check re-runs once, with the reason) when QA made no successful tool call, never opened a deliverable (CSV/Excel files the system already measured count as opened), cited voided evidence, or did not recompute the key numbers.
- **Key numbers are recomputed independently.** A Task specification can list `key_numbers` (name, how to compute it from the raw data, tolerance, default 1%). QA reads the delivered value from the deliverable and recomputes it with its own short script from the user's input files, and reports both in `recomputed`. The system compares them itself: a difference beyond the tolerance fails the Task with both numbers in the finding. A recomputed value that did not appear in the output of a QA script that read the raw data, or a delivered value no tool showed, does not count. The planner must list key numbers for a modelling/forecast Task; the Specialist sees them in its specification and is told to print them.
- **Programmatic checks before QA.** Deliverables are now also measured when they are PDF (pages, text length, embedded images), Word (paragraphs, images), Excel (images/charts), HTML and notebooks (images). Against the specification: an output whose `must_contain` asks for a chart but contains 0 images, listed columns missing from a CSV/Excel header, and an acceptance check with an explicit row count ("has 22 rows") that does not match send the Task back before QA, with the exact problem.
- **Key numbers on the Task page.** Task details show "Key numbers (QA recomputes)", and the Edit form has a Key numbers field (`name | how | tolerance`). Saving the form no longer drops them.
- Each QA run writes a `task.qa_verification` activity log entry: original and final decision, grounded/voided evidence, files opened, key-number results, image count.

#### Changed
- **Verdict rules.** `blocked` is only for a deliverable QA could not open or read. When QA says blocked but read every deliverable and names a concrete defect, it is treated as fail. "Could not verify" findings stay blocked.
- **Wrong format is rewritten, not discarded.** A QA reply that is not the required JSON is sent back to the QA model once (no tools) to be rewritten in the format; only if that also fails does it count as no verdict.
- **No deliverable, no QA.** A Specialist reply that wrote no file at all (also for Tasks that name no file) is rework; QA is not run for a Task with no file to check.
- The second QA run of the same result is told why the first was not accepted (`previous_qa_problem`).
- `pdf_read_text` now says `complete: true` and "This is ALL the text of the PDF: N page(s), N characters in total. Nothing is cut off. / 这是 PDF 的全部文字…" when nothing was cut, and "PARTIAL: …" when it was.
- Default prompts `process.qa_review`, `process.qa_rules` and `process.task_planning` updated (evidence, blocked rule, `recomputed`, `key_numbers`). If you edited them on the Prompts page, it shows "default updated"; the rules the system depends on are also added by code, so edited prompts still work.

#### Follow-up patches
- **2.21.1.1** — unusable key numbers paused a project; a plan sent as a string was "more than 100 tasks"
- **2.21.1.2** — wrong results passed QA (key numbers recomputed from the deliverable)
- **2.21.1.3** — the system's recompute script was refused for a file named in a comment
- **2.21.1.4** — the recompute script kept failing on dates; the QA Agent was made a Task's executor

### 2.21.0 — Task specifications: plans a Specialist can carry out; edit Tasks on the page or in chat

#### Why
In a test project four of six Tasks had to be rewritten by hand before a Specialist could do them. The planning prompt asked for a "short description" and a "concise" plan, and the plan tool only had name, description, deliverables and completion criteria: there was nowhere to say which file and columns to read, how to do the work, what earlier Tasks produce, what the output must contain or what not to do.

#### Added
- **Task specification.** Every Task can carry `goal`, `inputs` (file, columns, source = task_key / upload / existing), `method` (2-8 steps), `outputs` (file + what it must contain), `out_of_scope` and `checks`. Stored in the new `sys_tasks.spec_json` column (migration v027).
- **Overall approach.** A plan has an `approach` — unit of analysis, method, assumptions, how the Tasks fit together, open questions — kept on the Project (`planning_approach`) and shown above the Task list on the Execution page.
- **The planner must fill the specification.** `create_project_task_plan` requires name, goal, method and checks per Task and offers inputs, outputs and out_of_scope. Before saving a plan from the Main Agent the backend checks it and sends every problem back for a fix:
  - method missing or too thin; an output without what it must contain; no acceptance check;
  - an input that is neither an upload/existing file nor another Task's output, or whose named source Task does not output it;
  - row or month counts that disagree with the uploaded data (e.g. "36 months" when the data covers 22).
  Dependencies on the Task that produces an input are added automatically; deliverables default to the listed outputs.
- **Rewritten planning guidance** (`process.task_planning`): a Specialist reads only its own Task, so each Task must be complete on its own; approach first; facts from the data profile; summary Tasks assemble earlier work instead of redoing it; Tasks sized for a small local model; one complete example Task. If you edited this prompt, the Prompts page shows "default updated".
- **The Specialist receives the specification** as a "TASK SPECIFICATION" block (goal, inputs with their source, numbered method, outputs, out of scope, acceptance checks) plus the Project approach.
- **QA receives the acceptance checks and required outputs** and is told to verify each one with the tool result that proves it.
- **Edit a Task on the page.** Task details (Execution page → a Task → Steps) show the specification and an **Edit** button: name, description, goal, inputs, method, outputs, out of scope, checks, completion criteria, and "reset to Not started and run again" (retries and QA reset too; the saved script of the old approach is set aside so the new run starts from the new description). Running Tasks cannot be edited; stop the execution first.
- **Or ask the Main Agent.** `update_project_task` accepts the specification and `reset_for_rerun`, so "change Task 3 to forecast by month and run it again" in the Project chat works too. `PATCH /api/v1/tasks/{id}` accepts `spec` and `reset_for_rerun`.

#### Changed
- Plans created through the API without a specification still work; the checks apply to plans from the Main Agent.

## 2.20 — PDF reading tools so QA can check PDF deliverables

### 2.20.0 — PDF reading tools: QA can check PDF deliverables

#### Added
- **`pdf_read_text`** — page count, the text of each page (up to 4,000 characters a page, 14,000 in all; pass `pages` for others) and how many images each page has, plus the title and author when set. A PDF without a text layer is reported as such.
- **`pdf_extract_tables`** — the ruled tables of a PDF as rows of cells (up to 10 tables, 30 rows each).
- Both are read-only and come with file reading, so QA, the Main Agent and every Specialist that can read files have them. They use pypdf and pdfplumber (part of the Data analysis libraries). The PDF group on the Tools page is no longer "planned", and the PDF Processing capability is available; turning the PDF group off removes the two tools.

#### Fixed
- QA could not check a PDF deliverable: `workspace_read` only reads UTF-8 text, so the QA Agent wrote its own pypdf script, which failed, and judged the retail sales report "cannot verify" twice. QA's instructions now say to read PDFs with these tools and not to write scripts for that.
- `workspace_read` on a PDF now names the PDF tools instead of saying document parsing is not enabled.

## 2.19 — Python library management; plans of at most 8 Tasks; Stop/Continue; scripts repaired instead of rewritten

### 2.19.2 — Stop and Continue execution as one pair (2.19.2.0 – 2.19.2.4)

#### Added
- **Stop execution.** A running project can now be stopped from three places: the Execution page (the button under Runtime Monitor shows "⏹ Stop execution" while the project runs and "▶ Continue execution" after it stops), the "Stop execution" button on the newest "Execution resumed" notice in the project chat, or a short message in the project chat such as "停止", "暂停一下", "stop" or "pause execution". Longer sentences that only contain the word, such as "停止使用 pandas", are passed to the Main Agent as usual. The Main Agent also has a `stop_project_execution` tool.
- Stopping cancels the background worker and the running attempt, puts the interrupted task back to "not started" without using up one of its retries, marks the run as paused, and posts "⏹️ Execution stopped" with the interrupted task names and a "Continue execution" button. Finished tasks and deliverables are kept. Stopping asks for confirmation first.
- **A stopped project stays stopped after a backend restart.** Before, the only way to keep a project from auto-resuming at startup was to edit the database.
- "Continue execution" picks up the unfinished tasks. Only the newest notice in a project chat keeps a live Stop or Continue button.
- `POST /api/v1/projects/{project_id}/stop`.

#### Changed
- On the Execution page, the main button at the bottom is now the single Start / Stop / Continue control; it no longer shows "Continue Project Execution" while the project is already running.

#### Follow-up patches
- **2.19.2.1** — Fix the saved script instead of rewriting it; stay in scope; PDF deliverables checked
- **2.19.2.2** — The user's uploaded files reach the Specialist; requirements stay with the Task they belong to
- **2.19.2.3** — A failed script explains itself: failing line, the called function's real docs, repeated errors
- **2.19.2.4** — Tasks run in plan order; the final QA Task runs last

### 2.19.1 — Task planning: up to 8 tasks, concrete merges, phases for large projects

#### Changed
- **A plan may have up to 8 tasks** (was 6; `LOCAL_AGENT_MAX_PLAN_TASKS` still overrides). A final QA task stays part of the plan: it is the overall acceptance check against the confirmed requirements.
- **Over the limit, the Main Agent is told exactly what to merge**, for example "remove only 1: merge "Regression Model Code" into "Multiple Regression Analysis"", keeping every other task and the final QA task. Merges pick a step and the single step that follows it; QA tasks are never merged. Before, the message said only "merge to at most 6 tasks", and the 4B model merged a good 7-task regression plan into one task carrying all 7 files.
- **Far over the limit (more than 12 tasks), the Main Agent does not merge**: it proposes delivering the project in phases (at most 8 tasks each, each with its own deliverables) and plans phase 1 once the user agrees.
- **One task with more than 4 files is sent back** to be split by deliverable (1-2 files per task, ending with the QA task).
- **Invented capability names are mapped to real ones when the word is unambiguous**: regression, forecasting, statistics, feature, analysis → Data Analysis; report, documentation → File Management; QA, validation, review → Quality Assurance; pandas, python, script → Python Execution. A task keeps at most one guessed capability, and none when it already names a real one, so a guess cannot leave a task with no matching Specialist. Other names are still dropped and reported. Before, every name was dropped and the task was assigned by file type: the regression task went to the Excel Specialist because one deliverable was .xlsx.
- Task deliverables may be `.py`, `.ipynb`, `.pdf`, `.docx`, `.pptx`, `.png`, `.jpg`, `.svg`, `.html`, `.zip`, `.parquet` or `.sql` files, as well as `.xlsx/.csv/.json/.txt/.md`. Before, a task whose only file was `regression_model_code.py` was rejected as "no concrete file".
- The planning prompt asks for 1-2 files per task, real capability IDs, only the confirmed deliverables plus needed intermediate files, a final QA task, at most 8 tasks, and phases for larger work. If you edited this prompt, the Prompts page shows "default updated".

#### Added
- **Deliverables that need a library that is not installed are flagged at planning time**: `.pdf` needs reportlab, `.docx` python-docx, `.png/.jpg/.svg` matplotlib. An install request is created (Install button under the Main Agent's reply and on the Tool page), or, with auto-install on, the Specialist installs it itself.
- `reportlab` (write PDF reports) joins the Documents bundle of the approved Python libraries and `requirements-analysis.txt`.

### 2.19.0 — Python libraries: approved list, one-click installs, Agent requests

#### Added
- **Tools → Built-in tools → Python → Libraries.** The approved list in two bundles — data analysis (pandas, numpy, scipy, statsmodels, scikit-learn, matplotlib) and documents (pypdf, pdfplumber, python-docx) — with the installed version of each package and an Install button per package and per bundle. Installs run `pip install` with the listed version range in the backend's own Python environment (the project `.venv`, the interpreter python_run uses), one at a time, up to 15 minutes, with the log shown live. New packages work in the next python_run without restarting the backend.
- **Your own packages.** A package name with an optional version range can be added to the list on the same tab, after a confirmation. URLs, paths, `git+` sources and pip options are refused.
- **Agents can request libraries** with the new `request_python_packages` tool: Specialists that have Python, and the Main Agent when a message asks to install something. Only listed packages can be requested. By default the request waits for you: an Install button appears in the chat reply and in the "Needs setup" list on the Tool page. With **"Let Agents install listed libraries without asking"** switched on, the system installs listed packages straight away. Nothing outside the list is ever installed by an Agent.
- **python_run knows what is installed.** Its description lists the installed libraries with versions and tells the model never to run pip. An `import` of a missing package now explains whether it can be requested or must be replaced. Before, the model tried `import pandas`, failed, and rewrote the script with the standard library.
- The Python row on the Tool page lists libraries that are not installed yet.
- `requirements-analysis.txt` installs the same set by hand: `.venv/bin/python -m pip install -r requirements-analysis.txt`. README and `docs/CONFIGURATION.md` describe both ways.

## 2.18 — Tool framework: built-in tools, API tools, keys and Capabilities on one page

### 2.18.0 — Tool framework: built-in tools, API tools, keys and Capabilities on one page

#### Added
- **Tool page, rebuilt.** Five tabs — Built-in tools, API tools, Keys & connections, Capability, System tools. Lists stay short; viewing, editing and testing happen in modals (Overview, Settings, Access, Test). A "Needs setup" list at the top names every tool that cannot run yet and why.
- **Built-in tool groups** are described by manifests in `backend/tools/manifests/` and found at start-up: file reading, file writing, Excel, Python, database query, database changes, web search; PDF, OCR, images and archives are listed as planned. Their code cannot be changed on the page; how they are used can: enable or disable, provider, settings (web search: results per search), the description the model reads and the scene hints (each with Restore default).
- **Status is computed, never hand-written.** A group is Ready, Needs setup (missing key or dependency, named), Disabled or Planned. Only ready tools are offered to a model: a tool assigned to an Agent but not ready is listed as unavailable instead of failing mid-task.
- **Keys & connections.** Keys entered on the page are stored in `~/AgentWorkspace/.agent_state/secrets.json` (mode 600), outside the repository and never in Git. The page and the API show only the last four characters. A variable in `.env` with the same name still wins. Keys are replaced with `***` in error messages and logs. The SerpApi key has a Test button that reads the account's remaining searches without using one.
- **One `web_search` tool** for the Main Agent and for Specialists with the Web Search Capability (it was Main-Agent-only and hard-wired to `.env`). Provider: SerpApi; the key now goes in as the `api_key` query parameter. Results are short snippets plus the answer box (weather, exchange rates). The tool description carries the user's location from Settings, or asks the model to ask for it.
- **Requests about live information get web search automatically**: weather, news, exchange rates, prices, "today", "right now" and similar words (Chinese and English, editable as scene hints). "查一下今天的天气" used to get no tool at all. When web search is not set up, the Main Agent is told so and points the user to the Tool page instead of claiming it cannot search.
- **API tools**: authentication can be none, Bearer header, custom header (e.g. `X-API-KEY`) or query parameter (e.g. `api_key`), bound to a credential from Keys & connections; fixed parameters sent on every call; result fields that keep only the needed parts of the response; scene hints; a Test tab that works before the tool is enabled. The description must be at least 20 characters, because it is what the model reads. "Service on this computer" allows a `localhost` / `127.0.0.1` / `[::1]` endpoint you run yourself; other private addresses stay blocked.
- **Optional tools are capped at 8 per turn** (tools picked by scene hints, including web search); tools ranked by scene match come first. Tools a Task needs are never counted or removed.

#### Changed
- **Capabilities page merged into the Tool page** (Capability tab, read only); the left navigation has one item fewer. Each Capability lists its tool groups and the Agents that have it, and its status comes from those groups.
- **Capabilities: 13 → 11.** Data Cleaning and Data Export granted exactly the same tool as Workspace File Management and are merged into it. Stored Agents, Task plans and planner output that still use the old IDs keep working: the IDs resolve to File Management, and "Data Cleaning" / "Data Export" are kept as descriptive skills for Specialist matching. The built-in Data Analyst now defaults to Data Analysis, File Management and Python Execution.
- Web Search is a real, assignable Capability (it was "planned"). Agent cards show "Needs setup" or "Disabled" with the reason when a Capability's tools are not ready.
- The System Core prompt (P1) now says Specialists have web search only with the Web Search Capability. If you edited P1, the Prompts page shows "default updated".
- `.env.example` no longer sets `OLLAMA_MODEL` (copying it used to switch the default model to qwen3:1.7b); every line is commented. README and `docs/CONFIGURATION.md` describe setting keys on the Tool page.
- Your existing API tools are kept unchanged. One whose description is under 20 characters shows "Needs setup" until the description is longer; one that looks like the built-in web search gets a note, and deleting it is up to you.

#### Not yet covered
- PDF, OCR, web page reading, call history and monthly quotas (phase 2); image and archive tools, MCP (phase 3).
- The description the model reads can be edited for web search only; other built-in groups keep their built-in descriptions.

## 2.17 — Interface and display language, formulas in chat, mixed-model execution, QA disputes

### 2.17.0 — Interface language, display language, formulas in chat, mixed-model execution and QA disagreements

#### Added
- **Settings → Language.** One setting for the language of what the user reads in chats: system messages, card buttons, and model output (answers, project and task names, task descriptions, QA findings).
  - Choices: follow system (default), 简体中文, English. "Follow system" uses the language the browser reports on load (it follows the macOS language); before any browser has reported, the backend's locale (`LANG`/`LC_*` or macOS `AppleLanguages`) is used.
  - Stored in `~/AgentWorkspace/.agent_state/ui_settings.json`; API `GET/PATCH /api/ui-settings`.
  - A change applies to new content only. Stored messages, tasks and checklists are never rewritten. A confirmation card that is still waiting is re-rendered in the new language at the next edit.
  - File names, paths, code, quoted error messages, data values and requirement text quoted from the user are never translated.
- **Output-language layer in every model call** (`backend/core/language.py`). Prompts stay in English; each call gets a short "# Output Language" layer placed just before the current request: Main Agent, task planning, Specialist, QA, the minimal recovery profile and team planning. It is not editable on the Prompts page and adds about 120 tokens (by the app's own estimate).
- **Formulas in chat.** Messages render `$…$`, `$$…$$`, `\(…\)` and `\[…\]` with KaTeX (`frontend/src/markdownMath.jsx`). Prices such as "$5 and $10" or "$5-$10", and `$HOME` inside backticks, stay plain text. `*`, `_` and `|` inside a formula are no longer read as Markdown, and closing punctuation after an inline formula ("$c$。") no longer wraps onto its own line. Run `npm install` in `frontend/` once (adds `katex` 0.19.1).

#### Changed
- System messages chose their language by guessing from the project name, the checklist or the last message, so one chat could mix languages. They now all follow the setting: completion/pause/failure notices, "execution started", Playbook messages, the requirement block appended to task descriptions, quick-project cards and buttons, the project-initiation and proposal cards, the "output limit" and "tool-call limit" replies, and the time-budget and internal-error pause reasons. The old guess is kept only as the last fallback, when no language is known at all.
- The "Discovery saved" and "tool-call limit" replies showed a literal `\n`; they now break lines.

#### Added (QA disagreements)
In one run, a 4B Developer named the wrong region as "highest" with an invented amount, and a 4B QA summed the 数量 column and called it the order count. The Developer then "fixed" a correct number to match QA. Both had re-computed the numbers with their own scripts. QA also rejected a correct README because its own check script crashed.

- **Numbers computed by the system** (`deliverable_checks.data_facts`). For every CSV and worksheet in `artifacts/`, code computes the row count (for a CSV: "a record/order count means this number"), the total, minimum and maximum of each numeric column (per-unit columns such as 单价 get no total), and the totals per group for columns with 2–12 values and per month for date columns, naming the largest group. ID columns where every value is unique are not used as groups.
  - The Specialist gets these as `system_facts`, computed from its input files (its own earlier outputs are excluded because they may be stale), with "use these numbers; do not re-compute them".
  - QA gets them for every file. Its instruction says they are authoritative: compare against them, do not re-compute.
- **QA "could not verify" is not a defect.** The QA instruction now asks for `blocked`, not `fail`, when a check could not be made, because `blocked` re-runs the check while `fail` sends the Task back for rework. If a `fail` still has only findings like "无法验证…", it is treated as `blocked`.
- **A rework can object.** The feedback after a QA rejection now says QA can be wrong: check each finding against `system_facts`, fix the right ones, and end with `DISPUTE: <finding> — <evidence>` for a wrong one.
- **Main Agent ruling.** If QA fails a Task again and the Specialist objected, the Main Agent rules once. It gets no tools, only the requirements, QA's findings, the objection, the deliverable text and `system_facts`. It must return `qa`, `specialist` or `unsure`, and any ruling without evidence counts as `unsure`.
  - `specialist`: the Task passes and the review records the ruling.
  - `qa`: the next attempt reads the ruling as its feedback. If the retry window was used up, one more attempt is allowed.
  - Either way, a "⚖️ Main Agent 已裁决" message shows the ruling, its reason and its evidence.
- **The user decides** when the Main Agent cannot rule, cites nothing, or the same Task is disputed again after a ruling. Execution pauses with a "⚖️ QA 与 Specialist 意见不一致" message showing both views, the Main Agent's note and the system numbers. Its buttons are 「接受当前结果」 and 「按 QA 意见返工」 (`POST /api/v1/projects/{id}/tasks/{task_id}/qa-dispute`).
  - While waiting, the Task is held under review so nothing re-runs it. "Continue execution" only posts a reminder, and the buttons stay until a decision.
  - After "rework", that Task gets no more objections or rulings.
- **Setting.** Settings → QA 分歧: "先由 Main Agent 裁决" (default) or "都问我" (`qa_dispute_mode` in `ui_settings.json`).

#### Changed (execution)
- Specialist and QA model calls are streamed. The 600-second HTTP timeout then applies between chunks, so a long Thinking round of qwen3:4b on an 8 GB M2 is no longer cut off as `ReadTimeout` before the "Thinking produced no output" fallback can run.
- A model that refuses Thinking (HTTP 400 "does not support thinking", e.g. qwen2.5-coder:3b) gets the request again without it. Later requests for that model omit it.
- Tool calls a model writes as text (a ```json block, `<tool_call>` tags, several bare objects, or one with a stray closing brace) are executed when they name a tool supplied in that request. A call whose JSON is broken gets one correction message, then fails with "Invalid tool-call JSON", which names the model and suggests one with native tool calling.
- "Continue execution" re-queues blocked Tasks whose failure was outside the Task, such as a model error. A Task stuck on its own content stays blocked unless the Task, its Specialist or the Agent's model changed. When nothing can run, one "没有可以继续执行的任务" message replaces the old "resumed" + "paused" pair.
- Only the newest notice keeps a live "Continue execution" button.
- A Project Chat reply that promises to retry or start but called no tool gets a system note and a "Continue execution" button.
- A Playbook no longer hands the Specialist last run's written documents (their numbers were copied verbatim). Only the file name and its headings are shown.

#### Added (time zone, location, pages)
- **Time zone and location** (Settings → 时区与位置).
  - Times are stored in UTC and now shown in the user's time zone everywhere: task start/end, execution jobs, QA reviews, prompt and plan versions, chats and projects. The time zone follows the computer by default: the browser reports its zone on load, and the backend's own zone is the fallback. It can be set explicitly.
  - The Main Agent's "LocalTime/Timezone" (P5) uses the same zone, as an IANA name.
  - Location is optional and only what the user types; there is no IP or GPS lookup. It reaches the Main Agent as `Location=…`. When it is unset, P5 says "not set; ask the user if a request needs it", for weather or local news later.
  - Stored in `ui_settings.json` (`timezone`, `system_timezone`, `location`).
- **Prompts page.** Groups start collapsed except the one of the open prompt. A collapsed group shows its count and a dot when one of its prompts has an updated default.
- **Prompts ↔ Agent Management.** Checked and covered by a test: the role level is built from the Agent registry on every load, so a new custom Agent appears, a rename updates its title and a deleted Agent disappears.
- **Chat page.** Categories and project groups start collapsed except the branch holding the open chat. "全部对话" was removed.
- **Projects list.** Each project shows two lines of its objective with "…", followed by its status and counts.
- **Overview.** A long objective is clamped to four lines with 「展开全文 / 收起」. A description identical to the objective is no longer shown twice.

#### Fixed
- Task Start/End (Execution table and task detail) were always "—": the page read `actual_started_at`/`started_at`, which do not exist. It now shows `actual_start`/`actual_completion`, or the planned dates. The task description keeps its line breaks.
- A checklist item that continues a "任务N（…）：…" block now stays with that block's Task, and a block header that names an Agent goes to that Agent's Task. Before, "不要写 Python" (said for the Excel task) was matched by word overlap to the Data Analyst task, whose own requirement is to use Python. This is fixed in both the Playbook path and the normal planning path.

#### Added (interface language)
- The frontend's own text now follows Settings → Language: page descriptions, hints, buttons, notices, confirmation dialogs and error messages (about 290 strings in the Chat, Projects, Workspace, Capabilities, Settings, Agents, Tools and Prompts pages). In English they were still Chinese before.
- A language change applies at once, without a reload. "Follow system" uses the browser language until the backend answers.
- Removed two fixed decorations: "Ollama local" at the top right (always green; nothing checked Ollama) and the "本机用户 / 聊天记录保存在本地" row at the bottom of the chat sidebar (its "···" did nothing).
- Stored values are not translated: the "未分类" category and existing category names stay as they are, and `/搜索` still works next to `/search`.

#### Not yet covered (step 3)
- In Chinese, headings and labels that were written in English (for example "Projects", "Workspace", "Refresh") stay in English.
- Backend error messages (about 300), including errors handed to Specialists such as "缺少交付物".
- The Main Agent recovery instruction ("[系统] 检查当前项目执行问题…") is model-facing and stays as it is; the model answers in the selected language.

## 2.16 — Conversational project delivery loop; Prompt Management; python_run sandbox; requirements and Playbooks

### 2.16.0 — Conversational Project Delivery Loop & UI Polish (2.16.0.0 – 2.16.0.3)

#### Added
- Quick Project creation from Chat: the Main Agent calls a `propose_project` tool, the user confirms on a card, and the backend creates the Project, activates the initial P4 baseline automatically and starts execution.
- Project outcome notices in the Project Chat: completed / waiting-review / blocked / failed messages list deliverables (file names and sizes), Task results, a result summary and the project folder path.
- Notice actions: "Open deliverables folder" and "Open project Workspace" buttons (`POST /api/v1/projects/{id}/open-folder`), and a "Resume" button on pause notices (`POST /api/v1/projects/{id}/resume-from-chat`) that posts a "resumed" notice.
- Live execution state: `project_execution_state()` is injected into every Main Agent turn as LIVE PROJECT EXECUTION STATE, and `get_project_orchestration_context` returns an `execution_state` block, so the Main Agent no longer guesses whether a Project is running.
- `GET /api/chats/{id}/revision`; the frontend polls it every 8 s so notices posted by the background worker appear without a manual refresh.
- Version number shown at the bottom of the left sidebar (from `/api/status`).

#### Changed
- Intent handling is bilingual (Chinese/English) and relies on model intent plus tool calls instead of hard-coded phrases.
- Left navigation order: Chat & Inquiry first, then Projects; the app opens on Chat.
- The Chat page reopens the last-used conversation (remembered locally; falls back to the most recently active chat).
- The default category for new chats is `Chat` instead of `工作`. Existing `工作` chats are migrated to `Chat` once at startup; `Chat` is protected from deletion.
- Empty custom chat categories are hidden in the sidebar (Project and Chat are always shown).
- Project Team tab shows only Assigned Specialists; the Available Specialists table was removed (manage all Specialists on the Agents page).
- Projects list "Team" count and the Overview resource card now include Specialists assigned through Tasks.
- Completed Projects show "Completed" consistently in the header and badges, with a "delivered" lifecycle badge; the P4 warning is no longer shown on completed or cancelled Projects.
- Removed the leftover prototype note from the Workspace page.

#### Fixed
- QA: lenient parsing of QA decisions (code fences, slightly malformed JSON), retry of pending QA in the worker, a single nudge when the model returns an empty reply, and path aliases so `artifacts/...` and `workspaces/<pid>/artifacts/...` resolve correctly.
- Deliverable enforcement, `python_run` support and Task Plan validation for Specialist tasks.
- P4 auto-activation when execution starts.
- Outcome notices go to the most recently used Project Chat.

#### Follow-up patches
- **2.16.0.1** — Main Agent Self-Recovery & Database Export Fixes
  - Main Agent self-recovery: when background execution stops on a problem the Main Agent can fix (a task no Specialist can take, blocked tasks, a dispatch error), the backend starts one Main Agent turn in the Project Chat. That turn includes the error, the unfinished tasks with their IDs and capabilities, and the available Specialists. The Main Agent can repair the task (`update_project_task` now accepts description, completion criteria, deliverables and required capabilities), reassign it, and resume. A project gets at most 2 recovery turns in total until the user writes again (see the fifth test run below); then the Main Agent explains what the user needs to do. In the Chat these turns appear as a collapsible system note.
  - A failed database pre-check is now passed to the Main Agent as context ("retry with the database tools yourself, or ignore it if the task does not need the database") instead of replacing its reply. The canned failure text is used only when the Main Agent produced no reply.
  - `export_tables_to_excel` and `list_exportable_tables` for Tasks that declare `database_query`. They export whole application tables to one `.xlsx` in one call: one sheet per table, header = columns in table order, read-only connection, table names validated against `sqlite_master`. An "export tables to Excel" project is now one Task and one tool call instead of many SQL rounds.
- **2.16.0.2** — Stabilisation: confirmed requirements, Playbooks and per-step model settings
  - **Confirmed requirement checklist.** The project card shows the request as a numbered checklist (R1..Rn). Before confirming, the user can edit it: add an item by saying it, remove one with "删除 R3" / "remove R3", or change one with "R2 改为 …" / "change R2 to …". The Main Agent's `propose_project` tool fills the checklist and copies numbers, formats and limits exactly; requests that skip the model are split into one item per sentence or numbered point. The checklist is stored per project (`sys_project_requirements`).
  - **Requirement coverage, enforced by the system.** Each task in `create_project_task_plan` lists the requirement codes it delivers. After the plan is saved:
  - **Per-requirement QA.** QA receives the task's requirements and must return a pass/fail result for each one. A "pass" verdict that marks any requirement as failed counts as a fail, and each finding names its requirement code.
  - **System checks on deliverables.** These run before QA and need no model:
  - **Playbooks.** A project whose tasks all passed gets a "保存为 Playbook" / "Save as Playbook" button; typing "保存为 Playbook" in the project chat also works. A Playbook stores:
  - **Per-step model settings** (`backend/core/generation_profiles.py`).
  - **Total time cap per execution run** (default 3 hours, `LOCAL_AGENT_PROJECT_TIME_BUDGET_SECONDS`). When the cap is reached, execution pauses with a notice and a "继续执行" button. Finished work is kept, and no Main Agent recovery turn is started.
  - **End-to-end tests with a scripted model** (`backend/tests/test_e2e_project_flow.py`). Everything except the model is real, from the chat card to the completion notice. Six scenarios:
- **2.16.0.3** — Prompt Management, python_run sandbox, slimmer Main Agent prompt
  - **Prompt Management page** (new "Prompts" item in the left navigation). It manages every prompt above the project level; project prompts stay on each project page.
  - **Playbook tab.** Lists saved Playbooks with use and success counts, the requirement checklist, each task's Specialist and dependencies, and the recorded tool calls (including the python_run script). Playbooks can be deleted.
  - **Model settings tab.** Shows the effective Thinking setting per step, the seed, the Thinking output cap, the sampling mode and the environment variable that changes each one.
  - **Inline checklist editor.** The confirmation card has an "编辑需求清单 / Edit checklist" button: edit, delete or add items in place. Saving sends the whole list as one chat message, which replaces the pending checklist.
  - **python_run is confined to the folders agents may already use** (`backend/tools/python_sandbox.py`).
  - **Database export totals.** `export_tables_to_excel` returns `rows_written_total`, `rows_total_all`, `tables_with_rows` and `empty_tables`, and tells the Specialist to copy these instead of adding numbers up. `list_exportable_tables` returns totals as well.
  - **Index sheet.** When a table name had to be cut to Excel's 31-character sheet limit, the workbook gets an `_index` sheet mapping each sheet to its full table name and row counts. `index_sheet` is `auto`, `true` or `false`; workbooks without shortened names are unchanged.
  - **Capability check while planning.** Task capabilities are checked against the live capability list.

## 2.15 — Main Agent context and execution reliability; built-in Specialist team

### 2.15.0 — Main Agent Context & Project Execution Reliability (2.15.0.0 – 2.15.0.2) · 2026-12-11

#### Fixed
- Bound-Project intent routing now recognises concise execution commands including “启动项目 Execution”, “执行本项目” and equivalent English forms before broad new-project Discovery patterns.
- Project-wide execution requests are classified as existing-project operations so the management mutation toolset, including `start_or_resume_project_execution`, is exposed for the bound Project.
- Read-only SQLite tools are no longer exposed by default on ordinary Project/Chat turns. They are registered only when the current request is explicitly a database query, preventing SQL fallback from becoming an accidental substitute for missing Project APIs.
- Tool results are compacted only when re-entering model context. Full original tool results remain persisted in the Chat transcript; large schema/query responses no longer get replayed verbatim into every subsequent inference.
- Historical tool messages are compacted before context assembly, and the model request boundary performs a final compaction pass with a context-window safety check. Requests that still exceed the configured window are rejected before sending to Ollama rather than issuing an over-context inference request.

#### Added
- Added a reusable, loss-aware tool-result compactor with metadata preservation, bounded arrays/strings and explicit truncation metadata.
- Added regression coverage for bound-project execution routing and tool-result compaction.

#### Follow-up patches
- **2.15.0.1** — Built-in capability defaults for the standard Specialist team; sample project
  - Added a 20-row sample sales dataset, acceptance criteria and expected category summary.
  - Added deterministic registered-tool-chain and project-worker end-to-end regression tests. These validate backend orchestration and local file tools without claiming live Ollama inference.
- **2.15.0.2** — Execution Worker Truthfulness & Project Team Runtime Visibility

## 2.14 — Autonomous project execution; unified execution workspace; Task-level QA

### 2.14.4 — Task-level QA & Completion Governance (2.14.4.0 – 2.14.4.2) · 2026-12-11

#### Added
- Added persisted Task QA metadata (`qa_required`, `qa_status`) and QA review records linked to Project, Task, Execution and Execution Job.
- Added QA review APIs for Task-level checks and project-level Integration, System, Regression and Delivery reviews. QA reviewers must be enabled QA Agents.
- Added a QA & Tests tab to Task Detail and a Project QA summary section to Execution.
- New Tasks require Task-level QA by default. Tasks that existed before this migration are grandfathered as `not_required` to avoid silently blocking active projects.

#### Changed
- Task completion is gated by required QA passing and by successful latest Execution and Execution Job states.
- Main Agent's automatic result check no longer treats non-empty Specialist text as sufficient completion when Task-level QA is required; it leaves the Task under review with QA pending.
- Project-level Delivery QA cannot pass while any non-cancelled Task remains incomplete or any required Task-level QA remains unpassed.
- QA findings and evidence are persisted once and exposed for both Task detail and project-level monitoring.

#### Fixed
- Prevented a Task from being marked Completed when its latest Execution Job or Execution record is interrupted, failed, cancelled or otherwise not successful.
- Prevented direct Task status updates and result acceptance from bypassing required QA.

#### Known limitation
- QA review persistence, validation gates and UI visibility are implemented. Automatic Main Agent dispatch of the QA Agent after each successful Specialist Task is not yet wired into the execution worker; QA reviews must currently be initiated through the QA review workflow/API. This is intentionally not represented as an automatically completed test.

#### Follow-up patches
- **2.14.4.1** — Project Execution Tool Routing & Full Replan Repair
- **2.14.4.2** — Bound-project operations take priority over new-project wording; full replans route to execution tools

### 2.14.3 — Project Status & Execution Workspace UI Refactor (2.14.3.0 – 2.14.3.1)

#### Added
- Added a persistent Project Status header shared across all Project Workspace tabs; removed the redundant Workspace title/subtitle row.
- Added unified lifecycle-derived English project status labels in Project detail and Projects list, with read-only automatic status refresh.
- Reworked Execution into Overview, Runtime Monitor and a single current Task Plan presentation.
- Moved Task Plan history behind an explicit Plan Change History control; historical snapshots remain read-only.
- Added Task detail tabs for Steps, Execution Jobs and Results, with execution attempts drawn from persisted recent execution records.

#### Changed
- Removed the routine Execution Authorised indicator from the Execution summary UI.
- Replaced the old version-list-first Task Plan layout and vertically stacked recent execution feed with a hierarchical Task Plan and task detail flow.
- Automatic status polling updates in-memory UI state only and does not create activity log entries.

#### Notes
- Runtime Monitor reports only fields currently exposed by persisted execution overview/team APIs. Model loaded state, detailed heartbeat telemetry and per-task structured step records are not fabricated when unavailable.
- Project list and detail status use the same lifecycle-derived display mapping; backend project list now includes lifecycle and active execution-run metadata.

#### Follow-up patches
- **2.14.3.1** — JSX Syntax Fix

### 2.14.2 — Main Agent Orchestration & Isolated Task Execution Contexts (2.14.2.0 – 2.14.2.2)

- Added a persisted Project Orchestration Context owned by Main Agent, plus a read-only `get_project_orchestration_context` Tool so Main Agent can inspect bounded authoritative Project state without replaying full Chat history.
- Added durable per-attempt Task Execution Jobs, independent Context IDs, task-only message transcripts, input/output artifact references and execution checkpoints.
- Specialist Task sessions use their own execution-job identity and do not load or replay the user's Project Chat transcript. Each Task receives only its own instructions, task-specific resources, shared read-only Project Prompt and explicitly declared dependency artifacts.
- Added structured artifact handoff from completed prerequisite Tasks to dependent Tasks; Task outputs are recorded against their own execution jobs.
- Kept current execution serial while making Task Jobs and Contexts independent for a future parallel scheduler.
- Strengthened Main Agent instructions: it alone interprets project intent, formulates structured tool operations, reviews backend results, determines subsequent actions and composes user-facing responses. Backend tools remain bounded executors, not alternate decision or conversation agents. Project-wide replan/reassign/start commands now use the persisted Project Orchestration Context plus a bounded recent-history window rather than replaying the full Project Chat transcript.
- Added migration v022 for orchestration contexts, isolated Task contexts, execution jobs, per-job messages and checkpoints.

#### Follow-up patches
- **2.14.2.1** — Ollama Post-Inference Runtime Verification Hotfix
- **2.14.2.2** — Main Agent Orchestration Recovery & Execution Start Fixes

### 2.14.1 — Unified Project Execution Workspace & Async Dispatch

- Consolidated Task Plan, complete task register, dependency analysis, assignments and execution history into one Project Execution page; removed the duplicate Tasks navigation page.
- Replaced manual Refresh Analysis dependency with a unified Refresh action and six-second live synchronization while Execution or Team is open. Refresh reads persisted state; it does not create tasks.
- Project Team now displays the persisted primary Specialist assignments and their task allocation, even when no separate formal Team record exists. Formal Team membership remains separately labelled.
- Moved Specialist dispatch out of the Main Agent tool request into a background serial worker. Execution start now returns queued state promptly, preventing the 120-second tool timeout and the subsequent duplicate-call dead end. Persisted active runs are re-queued automatically after application restart.
- Made repeated start/resume and task-list tool calls safe for idempotent recovery. Fixed the list_project_tasks tool contract to return an object rather than a raw list.
- When a local model supplies parent_task_key but omits an explicit dependency array, the backend materialises those parent links as finish-to-start dependencies; explicit dependency arrays remain authoritative. Added migration v021 to backfill legacy projects that have parent_task_id hierarchy but no dependency graph.
- Improved Project execution status reporting so queued dispatch is not misreported as a failed start.

### 2.14.0 — Conversational Autonomous Project Execution

- When the Product Owner explicitly starts a Project with no formal Tasks, Main Agent now creates the initial actionable Task Plan from the approved objective and scope without asking for a second confirmation.
- Initial Task Plan version 1 is automatically approved under the already-recorded Execution authorization; later rolling-plan revisions remain governed separately.
- The execution-start tool contract now directs Main Agent to create a missing initial Task Plan before starting/resuming the workflow, avoiding the empty-task dead end.
- `not_assessed` data readiness is treated as an assessment state rather than a universal blocker. Synthetic/demo data tasks may proceed; tasks requiring genuinely missing external resources remain specifically blocked while independent tasks continue.
- Main Agent instructions and execution orchestration now handle routine dependency analysis, team formation, Specialist assignment and internal task-result checks automatically; successful non-empty results with recorded completion criteria are auto-accepted by Main Agent, and the workflow tool continues serially through dependency-ready tasks without a user review prompt. Product Owner authority remains for material scope changes, permissions, irreversible/external actions and final acceptance.

## 2.13 — Execution authorisation; Excel executor; Agent configuration consolidation

### 2.13.3 — Conversational Project Execution Authorization

#### Changed
- Treat the user's explicit "start execution" instruction as the Product Owner Execution Authorization; do not ask for a second confirmation.
- Automatically activate the initial P4 candidate on first execution start when no P4 version has ever been active. Later P4 revisions remain governed and are not silently activated.
- Automatically approve Task Plan versions created after Execution Authorization has been recorded.
- Automatically approve a generated Team Plan only when Execution is authorized and all Agent/model/Tool/permission checks pass with zero unresolved capability gaps.
- Updated Main Agent instructions to complete routine project planning and staffing through dialogue without redundant manual approval prompts; material scope changes and readiness gaps remain escalated.

### 2.13.2 — Specialist Agent management: remove and restore agents, modal editor (2.13.2.0 – 2.13.2.5) · 2026-12-10

#### Added
- Specialist Agent Management: custom and predefined Specialist Agents can be removed from the active team; predefined role templates are preserved and can be restored from the UI.
- Agent editor now opens in a modal dialog instead of expanding inline on the management page.
- Role Instructions (P2) remain editable in the modal and are saved with the Agent configuration.
- Added a visible Removed Predefined Agents section with one-click restore.

#### Changed
- Agent deletion now uses a tombstone list for predefined roles in `specialist_agents.json`; role Markdown files are never deleted.
- Agent management API exposes removed predefined roles and supports restoring them.

#### Follow-up patches
- **2.13.2.1** — Specialist Agent Editor UI Refinement
- **2.13.2.2** — Agent Configuration Consolidation
- **2.13.2.3** — Permanent Predefined Agent Cleanup
- **2.13.2.4** — Project Initiation Routing and Chat Action Contract Fixes
- **2.13.2.5** — Proposal-Optional Project Initiation Repair

### 2.13.1 — Launcher installs dependencies added to an existing virtual environment (2.13.1.0 – 2.13.1.2) · 2026-12-10

#### Fixed
- Fixed startup dependency reconciliation for existing Python virtual environments. The launcher now detects changes to `backend/requirements.txt`, installs missing/updated dependencies, and verifies the Excel runtime dependency (`openpyxl`) before starting the backend.
- Prevented stale `.venv` environments from silently skipping dependencies added by a newer release.

#### Follow-up patches
- **2.13.1.2** — Short "yes" counts as approval only after an explicit approval request; mutation claims need evidence
  - Safe test-data reset command that creates a consistent SQLite backup and clears business/test records while preserving Agent and Tool configuration.

### 2.13.0 — Project-scoped Excel workbook executor for Specialists · 2026-12-10

#### Added
- Added a project-scoped Excel workbook executor for Specialist Agents with the `excel_processing` capability. Workbooks are written only beneath `AgentWorkspace/workspaces/{project_id}/artifacts/`.
- Added workbook inspection for QA, returning worksheet names, dimensions, formula counts and bounded sample rows.
- Added an `excel_specialist` role prompt and an assignable `quality_assurance` capability for read-only workbook inspection.

#### Fixed
- Specialist responses containing tool-call-shaped JSON in ordinary `message.content` are now rejected as failed execution. Only native `tool_calls` can trigger tools; an unexecuted JSON request can no longer be recorded as successful Specialist work.
- Added validation for Excel filenames, project scope, worksheet counts, row dimensions and path traversal.

## 2.12 — Discovery workflow controller and workspace analysis routing

### 2.12.1 — Workspace analysis routing for CSV analysis and forecasting requests · 2026-12-10

#### Fixed
- Added explicit `workspace_analysis` routing for workspace-scoped CSV analysis and forecasting requests; these requests are classified as temporary analytical work, not ordinary chat or formal Project initiation.
- Added deterministic recursive discovery of the newest CSV under the authorised `workspaces/` subtree, with symlink/hidden-path exclusions and bounded CSV schema/sample inspection.
- Added backend resource-discovery preflight so Main Agent receives the selected file path, modification time, column names and sample rows before model inference, avoiding model-led directory probing.
- Disabled the default SQLite query tool for workspace CSV analysis turns to prevent the model from treating the LocalAgentUI system database as the business dataset.
- Added explicit execution instructions to use workspace file evidence, avoid guessed SQLite tables, and keep Proposal/Project governance separate from one-off analysis.

### 2.12.0 — Persistent Discovery workflow controller with a nine-stage initiation workflow · 2026-12-09

#### Added
- Added a persistent Discovery workflow controller with an ordered nine-stage initiation workflow, stage checkpoints, events, idempotent transitions, and recovery state.
- Added Discovery workflow inspection and deterministic next-action endpoints at `/api/discoveries/{discovery_id}/workflow` and `/api/discoveries/{discovery_id}/next-action`.
- Added semantic decision states (`CONFIRMED`, `DELEGATED_TO_ANALYSIS_TEAM`, `PENDING_USER_INPUT`, `NOT_APPLICABLE`, `CONFLICTED`, `PROPOSED`, `SUPERSEDED`) while retaining legacy storage compatibility.
- Added bounded structured Discovery context assembly for the Main Agent.

#### Changed
- New Discovery records now create their persistent workflow run automatically.
- Discovery progress is synchronized from persisted evidence before model inference and after relevant Discovery tool operations.
- Active Discovery turns explicitly expose governed Discovery tools through tool-query routing.
- Main Agent context now includes compact workflow and semantic decision state rather than serializing the entire Discovery and registry without a bound.

#### Governance
- Discovery readiness, Proposal approval, formal Project creation, and execution authorization remain separate gates.
- Workflow synchronization never marks Discovery ready or creates/approves a Project by inference alone.
- P1-P6 prompt layers and the eight-stage Project Lifecycle are retained.

## 2.11 — Project management architecture: initiation package, Discovery, intent routing, thinking policy

### 2.11.5 — Chat deletion removes its business context and workflow state · 2026-12-09

#### Fixed
- Chat deletion now removes chat-scoped business context, conversation workflow state, and workflow checkpoints in the same database transaction as the Chat record.
- Chat-owned rows with cascading foreign keys (messages, summaries, chat memory, compaction history, and turn idempotency records) are removed with the Chat.
- Durable workspace, execution evidence, Discovery, decision registry, usage, and project knowledge records are preserved and detached from the deleted Chat where applicable.
- Project workspace navigation state is cleared before the Chat is deleted.

### 2.11.4 — Business Decision Registry linked to each Discovery · 2026-12-09

#### Fixed
- Added a persistent Business Decision Registry linked to each Discovery, independent of chat-history summaries and context compaction.
- Persisted decision values, status, authority, user evidence and source Chat; confirmed decisions cannot be silently overwritten by later model drafts.
- Distinguished confirmed decisions from delegated decisions. Delegated requirements and acceptance criteria are assigned to the analysis team and are not treated as missing user input.
- Injected the active or converted Discovery and its Decision Registry into Main Agent runtime context, so truncated chat history does not erase project decisions.
- Normalised legacy/string Discovery requirements, expected outputs and acceptance criteria into the backend's structured schema. Added a compatibility mapping for `data_source_decision` without allowing it to select a resource.
- Added explicit routing for owner phrases such as “确认立项” and “按照这个先立项”. When the Discovery is complete and has assessment evidence, the backend creates and links a Proposal draft with a generated ID.
- Kept Proposal creation separate from formal Project approval and execution authorisation.
- Removed Qwen-style embedded `<think>` content from final model Content when the model emits reasoning markers despite `think=false`; structured Tool Calls remain intact.

### 2.11.3 — Main Agent output length follows the model's output token reserve · 2026-12-09

#### Fixed
- Main Agent `num_predict` is now derived from the selected model's persisted Output Token Reserve instead of an independent 2,048-token default.
- Per-call generation is bounded by the configured runtime context window, estimated prompt size, and a 512-token safety margin.
- Model policy logs now report the effective `num_predict`, configured output reserve, estimated input tokens, and runtime context for diagnosis.

# Changelog

### 2.11.2 — Backend-driven Discovery progression after a data source is assessed · 2026-12-09

#### Added
- Backend-driven Discovery progression after a user-selected data source has a persisted assessment.
- Deterministic draft population for business objective, analysis requirements, expected outputs, acceptance criteria, and conditional feasibility.
- Reuse of explicit resource-selection confirmation as Discovery baseline evidence, without treating it as project approval.
- Structured Discovery progression diagnostics with updated fields and remaining validation gates.
- Regression tests for automatic progression and the no-assessment guard.

#### Changed
- Discovery no longer depends on an additional Main Agent tool-selection round trip to persist standard draft fields after data assessment.
- The workflow remains in feasibility review; this automation does not mark Discovery ready, create a Proposal, or authorize a Project.

#### Safety and governance
- Assessment evidence and resource selection remain backend-owned operations.
- User approval and formal project authorization gates remain unchanged.
- Feasibility is recorded as conditional until model validation and data suitability are actually demonstrated.

### 2.11.1 — Project Initiation Package & Single Approval (2.11.1.0 – 2.11.1.13) · 2026-12-06

#### Added
- Added V016 database migration for versioned Project Initiation Packages, immutable Project Baselines and baseline item snapshots.
- Added Project Initiation Package service and API operations to save, retrieve and submit a complete package for one Product Owner decision.
- Package validation requires Business, Data and Technical Scope, Readiness, Project Plan, Resource Analysis, Team Plan, Deliverables, Risks and Acceptance Criteria.
- Readiness must be `ready` or `partially_ready` with no blocking items before submission; UNKNOWN and BLOCKED cannot be submitted.
- A single proposal approval now materialises all three Scope versions as approved, stores the approved Task Plan, marks the Team Plan owner-approved, and creates an immutable Project Baseline.
- Added `GET /api/v1/projects/{project_id}/baseline` to retrieve the active approved baseline.
- Updated Main Agent role instructions for Plan First / Approve Once / Execute with Governance.

#### Changed
- Scope components can no longer be independently submitted or approved through the Project Scope API. They are approved as part of the Initiation Package.
- A package pending Product Owner approval cannot be edited. A requested revision creates a new package version and preserves the prior submitted version.

#### Compatibility
- V001–V015 remain unchanged. Legacy formal Proposal approval remains available when no Initiation Package exists.
- Project execution authorisation remains a separate governance gate after formal Project approval.

#### Follow-up patches
- **2.11.1.1** — Chat-first Project Initiation Testing
- **2.11.1.2** — New-project intent survives clarification turns; no Specialist dispatch before initiation
- **2.11.1.3** — Readiness requires verifiable evidence references
- **2.11.1.4** — Hybrid conversation intent router with six business-intent categories
  - Hybrid Conversation Intent Router with six business-intent categories.
  - Independent, persisted Project Discovery records and Chat workflow state.
  - Discovery lifecycle, requirements, expected outputs, data-source decisions, assessments, feasibility, acceptance criteria and confirmation records.
  - Explicit cross-Chat Discovery search and resume.
  - Discovery REST endpoints and backend Initiation readiness gate.
  - CSV profiling for selected Discovery resources, including measured row counts, sampled missingness, numeric columns and detected business-date ranges.
  - Per-turn duplicate tool-call protection, invocation budget and workflow checkpoint fallback.
- **2.11.1.5** — Context budget estimates and CSV reliability
- **2.11.1.6** — Bounded conversation compaction; Main Agent latency in Discovery
- **2.11.1.7** — User messages kept in full; oversized tool results compacted only in replay
- **2.11.1.8** — Chinese "建立项目" recognised as a new-project request; routing timeout diagnostics
- **2.11.1.9** — Structured transport payload tracing (payload.jsonl)
  - Added structured transport payload tracing in `payload.jsonl`: validated frontend Chat request/response JSON, outbound SSE events, exact native Ollama request JSON, raw Ollama response chunks, normalized model responses, and Main Agent tool call/result payloads.
  - Added payload-size limits and credential-pattern redaction. Payload capture is opt-in in logging configuration and enabled by the diagnostic launcher.
  - Added request/chat/execution correlation fields to captured transport events.
- **2.11.1.10** — Leaner Main Agent role prompt
- **2.11.1.11** — Thinking Policy and Empty-Response Recovery
- **2.11.1.12** — Main Agent Output Classification and Response Gating
- **2.11.1.13** — Discovery Execution Routing and Thinking Budget

### 2.11.0 — Project Management Architecture Foundation (V015)

#### Added
- Added database migration V015 for versioned Business, Data and Technical Project Scopes.
- Added scope lifecycle states: draft, pending approval, approved, changes requested and superseded.
- Added immutable approved Scope snapshots, protected approved history from deletion, and enforced valid status transitions at database level.
- Added Data Scope provenance to project data requirements, including required/optional priority and validation metadata.
- Added Project Scope service operations and versioned Project Scope API endpoints for create, list, retrieve, submit, approve and request changes.

#### Compatibility
- Existing V001–V014 migrations remain unchanged; V015 is additive.
- Existing data requirement creation remains compatible when no Scope version is supplied.
- Existing resource registry and binding behavior remains available.

## 2.10 — Execution runs, chat attachments, per-model Ollama runtime, structured logging

### 2.10.8 — Centralized Structured JSON Logging (2.10.8.0 – 2.10.8.7)

#### Added
- Added a centralized Python Logging Manager with JSON Lines output and consistent UTC timestamps, logger/module/event fields, and execution context identifiers.
- Added configurable Application, Error, Model Runtime, and HTTP Access log channels with independent file routing.
- Added FULL, NORMAL, ERROR_ONLY, and DISABLED logging modes, optional LOG_LEVEL override, and launcher-level controls in START_LOCAL_AGENT.command.
- Added correlation/request context propagation for HTTP requests and Chat turns, including Chat, Project, Task, Agent, and execution identifiers where available.
- Added structured Main Agent Chat lifecycle and Specialist dispatch events; routed existing MODEL_RUNTIME events to the dedicated runtime logger.
- Added credential-pattern redaction, size-based log rotation, bounded backup retention, and critical-only stderr fallback when file logging is disabled.
- Added an ASGI request middleware that returns X-Request-ID and X-Correlation-ID response headers and records completed HTTP requests as JSONL.

#### Changed
- Backend startup now uses `python -m backend.run` so logging is configured before importing the FastAPI application.
- Uvicorn access logging is replaced by correlation-aware structured access events; Uvicorn error logs use the centralized application handlers.
- Backend launcher stderr diagnostics are stored separately from structured JSONL application logs.

#### Notes
- LOG_LEVEL is optional; when blank, LOG_MODE determines the threshold (FULL=DEBUG, NORMAL=INFO, ERROR_ONLY=ERROR).
- DISABLED disables file logging but retains CRITICAL stderr diagnostics.
- File handlers use synchronous rotating writes in this release to keep lifecycle and shutdown behavior simple; asynchronous queue-based logging remains a future performance option pending profiling.

#### Follow-up patches
- **2.10.8.1** — Enforce Runtime Context on Native Ollama Chat
- **2.10.8.2** — Deduplicate Persisted Streaming Assistant Messages
- **2.10.8.3** — Project Workspace Overview Foundation
  - Added a project-scoped Overview API that aggregates project identity, lifecycle state, task status counts, team membership, project conversations, execution runs, pending approvals, latest task plan, baseline milestones and recent activity from persisted records.
  - Expanded the Project Workspace Overview with task status, resource, planning, attention and recent activity panels backed by the new API.
- **2.10.8.4** — Project Detail Loading and Team Formation State Fixes
- **2.10.8.5** — Route Chat Team Requests Through Project Team Planning
  - Recognise explicit Project Chat requests such as “安排一下 team” as a Team Formation planning action instead of returning an unverified natural-language staffing suggestion.
  - Route the request through the existing Project Team Planning service, which reads the latest approved Task Plan, checks registered Specialist Agents, capabilities, models, Tools and permissions, and persists a versioned draft Team Plan.
  - Record execution evidence for successful and rejected Chat-triggered Team Plan requests.
  - Refresh the Team Workspace state after a successful Chat-triggered planning request so the saved plan appears without reopening the Project.
- **2.10.8.6** — Ensure Team Formation Chat Requests Reach the Updated Backend
- **2.10.8.7** — Fix Team Formation Chat Finalization

### 2.10.7 — Unified Per-Model Ollama Runtime Loading (2.10.7.0 – 2.10.7.1)

#### Fixed
- Strengthened Ollama model reload: explicitly sends an empty prompt with the selected model's persisted `options.num_ctx` and `keep_alive`.
- Waits for the prior runner to disappear from `/api/ps` before preloading, then polls runtime status and verifies the actual context.
- Retries a context mismatch once with a clean unload/reload; refuses model execution if the requested context is still not active.
- Added structured `[MODEL_RUNTIME]` logs for target context, preload options, unload, and actual-context verification.
- Routed Specialist Agent execution and Team Planner calls through the same per-model runtime verification used by Main Agent.
- Routed rolling conversation-summary model calls through the selected model's Runtime Profile.

#### Changed
- Runtime configuration is now enforced at every identified Ollama chat-completion entry point rather than only the primary Main Agent chat path.
- Bumped application version to 2.10.7.0.

#### Follow-up patches
- **2.10.7.1** — Task-Scoped Model Unloading and Main Agent Resume

### 2.10.6 — Per-Model Runtime Configuration UI

#### Added
- Installed Models entries are now interactive and open a model-specific Model & Context dialog.
- Runtime profiles are loaded and saved by the selected Ollama model name; newly discovered models receive their own default profile on first configuration access.
- The dialog exposes Target Runtime Context, Application Token Budget, Output Token Reserve, warning/recovery thresholds, Keep Alive, and read-only runtime status.
- Runtime status now compares the saved target context with Ollama `/api/ps` and explicitly reports `context_mismatch` when the loaded model uses a different context.

#### Changed
- Removed the fixed Main Agent-only Model & Context panel from Settings. Agent-to-model assignment remains in Agent Management.
- Installed model discovery remains dynamic; refreshing the model list does not hard-code model names or change Agent assignments.

#### Notes
- Keep Alive remains the Ollama idle-unload policy. This release does not introduce a separate cross-Agent runtime reference counter or immediate unload-on-last-task lifecycle manager.
- Runtime profiles for models no longer installed are retained in the local configuration file; they are not silently deleted.

### 2.10.5 — Reliable Chat Turn Recovery and Lightweight Global Chat (2.10.5.0 – 2.10.5.1)

#### Fixed
- Added a durable Chat turn-status endpoint backed by `sys_chat_turn_requests`, allowing the frontend to recover the final persisted Chat state after an SSE connection closes before the `done` event arrives.
- Global Chat and Project Chat now poll the turn-status endpoint after an unexpected SSE EOF instead of immediately marking an accepted turn as failed.
- Distinguished transport interruption from backend turn completion; a disconnected browser no longer implies that the underlying turn failed.
- Reduced Global Chat prompt assembly by excluding Project settings, Project catalogs, and the full Specialist Agent catalog when the Chat is not bound to a formal Project.
- Kept Project-specific prompt resources available in Project Chat.

#### Notes
- SSE remains the live transport. SQLite-backed turn status is the recovery source of truth; this release does not yet implement full per-event replay or WebSocket transport.
- HTTP errors such as context-budget 413 remain explicit backend errors and are not retried as network interruptions.

#### Follow-up patches
- **2.10.5.1** — Runtime Configuration Lifecycle Fix

### 2.10.4 — MainAgent Routing, Attachment Context and SSE Reliability

#### Fixed
- Corrected Server-Sent Events framing to emit real newline-delimited SSE records; the previous escaped separators could cause the browser stream parser to wait until the connection closed and report an incomplete response.
- Unified Global Chat and Project Chat on the same SSE consumer and flush the UTF-8 decoder tail before checking for the terminal event.
- Preserve the terminal SSE event when the backend task completes around a keep-alive timeout.
- Reuse a prior Chat attachment when a later user message explicitly refers to that file, provided the stored attachment still exists and remains an eligible text/CSV resource.
- Prevent generic attached-file questions from activating Project Root / Workspace filesystem operations.
- Stop activating Workspace output tools merely because an attached filename contains a CSV/XLSX extension.
- Return null for an existing Project that has no Team Plan; when opening such a Project, the UI asks the Team Planning endpoint to generate a draft rather than treating the expected state as an API error.

#### Behaviour
- Temporary file inspection and basic data analysis remain Chat-scoped and do not create a Proposal or Project.
- Explicit Project/source-code directory operations continue to use the Project/Workspace tool path.
- Team Plan generation creates a draft; existing approval rules remain in force.

### 2.10.2 — Chat Attachment Upload Repair (2.10.2.1 – 2.10.2.3)

- Added a dedicated `POST /api/chats/{chat_id}/attachments` endpoint for Chat attachments, separate from Workspace uploads.
- Chat attachments are stored in `AgentWorkspace/chat_attachments`, registered in the Global Resource Registry, and returned as workspace-relative context references.
- The Chat composer now uses its own file input and upload handler; eligible text/CSV/JSON/YAML/TOML files are added to the current Chat context after successful upload (according to the backend text-context allowlist).
- Upload errors are reported per file. Network failures now identify the LocalAgent API endpoint and suggest checking the backend service.
- Workspace upload behavior remains unchanged.

[2.10.2] - 2026-12-03

#### Added
- Added a Global Resource Registry for reusable files and datasets, independent of Project ownership.
- Added resource version records, Project Resource Requirements, Project Resource Bindings, Task Resource Bindings, and resource access grants (database migration v014).
- Registered uploaded files as global resources and inspected CSV/JSON headers and row counts; unsupported formats remain visible but are not marked data-ready.
- Added APIs to list global resources, define Project data requirements, bind resources to Projects and Tasks, and inspect Project Data Readiness.
- Added P4 Data Requirements & Usage Policy guidance, including dynamic rolling-window rules such as the latest 24 months without hardcoded dates.
- Passed Task-bound resource metadata, schema, selection filters, and access readiness into Specialist execution context.
- Added upload feedback distinguishing receipt, inspection, unsupported formats, and registration failures.

#### Notes
- The initial registry inspection supports CSV and JSON tabular data. XLSX and other formats are registered as unsupported for structured data inspection until a corresponding reader is implemented.
- Project-level data policy is documented in P4; task-specific resolved filters must be provided through Task Resource Binding. Automatic inference of date columns and fully automatic execution-time date-window resolution remain follow-up work.

#### Follow-up patches
- **2.10.2.2** — Chat Context and Attachment UX
- **2.10.2.3** — Attachment Send and Download Fix

### 2.10.1 — Persistent Project Workflow Runs, steps and events (2.10.1.0 – 2.10.1.1) · 2026-12-02

#### Added
- Added persistent Project Workflow Runs, ordered workflow steps, and append-only workflow events.
- Added idempotent start-or-resume workflow API and workflow status/pause endpoints.
- Added Main Agent tool `start_or_resume_project_execution` for explicit start/continue instructions in a Project-bound Chat.
- Linked workflow runs to the existing governed Project Execution Run and Specialist review lifecycle.

#### Changed
- Repeated start/continue requests reuse the active workflow instead of creating a duplicate workflow run.
- Main Agent instructions now require the real workflow tool result as evidence; emitting tool JSON alone is not execution.

#### Notes
- Specialist execution still follows the existing synchronous dispatch path in this release; durable background workers, heartbeats, checkpointed long-running tool execution, and multi-worker concurrency remain future work.

# Changelog

#### Follow-up patches
- **2.10.1.1** — Rolling summaries can no longer consume the whole input budget

### 2.10.0 — Durable project execution runs and Specialist result/review records · 2026-12-02

- Added durable project execution runs and Specialist execution result/review records (database migration v012).
- Added Main Agent orchestration APIs for execution overview, project execution start, dependency-aware ready-task discovery, and deterministic Specialist assignment based on declared capabilities and tools.
- Added serial project-task dispatch through the existing Agent Dispatcher and Specialist Runtime, with execution attempts, result persistence, error capture, and Agent status restoration.
- Added result review actions to accept, request revision, or reject Specialist output; accepted tasks unlock dependent tasks and contribute to project progress.
- Added one-step execution advancement and startup recovery for interrupted attempts, including retry-limit handling and Specialist availability restoration.
- Added project execution activity-log events. A formal Project Approval followed by the explicit Start command records the one-time Product Owner execution authorisation; an active Project Prompt (P4) remains a mandatory server-side gate.
- Changed Start Project Execution into an orchestration action: it now automatically assigns eligible Specialists and dispatches the first dependency-ready task, rather than only creating an execution-run record. The UI no longer requires a separate Auto-assign or Run Next Task click to begin.
- Kept the execution model local-first, single-model, and serial; no background worker or multi-agent concurrency is introduced in this release.

## 2.9 — Project-centric workspace and embedded Project chat

### 2.9.5 — Task-first project planning with dependencies, plan versions and approvals (2.9.5.0 – 2.9.5.10) · 2026-12-01

- Introduced Task-First project planning with dependency analysis, task-plan version snapshots, approval records, and Rolling Planning change history.
- Added formal Project Team and Team Member persistence, with task assignments able to reference project team members while retaining legacy Agent assignment compatibility.
- Added project task-plan analysis/version APIs and Team/member management APIs; Team formation now requires an approved Task Plan.
- Extended task metadata with deliverables, required capabilities, and required tools; added task hierarchy cycle validation.
- Updated Main Agent governance instructions to enforce Task Planning → Dependency Analysis → Resource Analysis → Team Formation → Assignment.
- Improved Chat category navigation: category selection toggles expansion, category actions use a separate menu, and the global create menu no longer lists every Project.
- Added Project Knowledge as a project-scoped, durable knowledge store, with typed records, source-Chat attribution, Main Agent proposals, retrieval, and archive lifecycle; kept it separate from P4 instructions and per-Chat memory.
- Added Project Prompt candidate review support, unified-diff preview, version history, and rollback-as-new-candidate; manual edits and Agent proposals share the same approval-before-activation lifecycle.
- Enforced strict Project Chat retrieval isolation: Project Chats retrieve only same-project Chat summaries/excerpts and project-scoped memory/knowledge, never global or other-project Chat history.
- Improved Project Prompt workspace navigation and sticky action controls; corrected newline serialization for saved prompt versions.

#### Follow-up patches
- **2.9.5.1** — Server-side Chat history access scopes
- **2.9.5.2** — Batch Task Plan creation tool for Project-bound chats
- **2.9.5.4** — Project context selector in the Chat header
- **2.9.5.5** — Unified Chat-to-Project binding persistence
- **2.9.5.6** — Task Plan persistence tolerates missing optional fields from local models
- **2.9.5.8** — Compact Project Details tab layout
- **2.9.5.9** — Project name in the breadcrumb
- **2.9.5.10** — Project Prompt editor replaced by a version history list

### 2.9.4 — Fixed "Project" category for Project chats (2.9.4.0 – 2.9.4.3) · 2026-12-01

#### Added
- Added a fixed, non-editable `Project` system category for Chats associated with formal Projects.
- Added Chat-to-Project assignment, reassignment and unlink actions from the Chat & Inquiry overflow menu.
- Added Project Chat creation shortcuts from the Chat & Inquiry create menu.
- Ensured Project-associated Chats appear under the corresponding Project in Chat & Inquiry and in that Project's Workspace Chat List.
- Added explicit New Chat and New Category actions to the Chat & Inquiry create menu.
- Standardized typography across category, Project and Chat rows.

#### Changed
- Kept Work and user-defined categories separate from the fixed Project category; user-defined categories remain renameable and deletable.
- Made `project_id` the source of truth for Project association; linked Chats are grouped under Project regardless of their former category.

#### Follow-up patches
- **2.9.4.1** — Compact Project Workspace layout and chat navigation
- **2.9.4.2** — Project chat list shows only the current Project's chats
- **2.9.4.3** — Context usage and compaction controls in Project chat

### 2.9.3 — Fix: Project Chat JSX syntax error (2.9.3.0 – 2.9.3.1) · 2026-12-01

#### Fixed
- Fixed an extra closing parenthesis in the embedded Project Chat message-list JSX conditional that prevented Vite from parsing `frontend/src/App.jsx` and loading the application.

#### Follow-up patches
- **2.9.3.1** — Three-level chat navigation: category → Project → chat
  - Added three-level Chat navigation: conversation category → associated Project → individual Chat.
  - Added collapsible category and Project branches while retaining non-Project conversations under their conversation category.
  - Made the full Project Chat row selectable and moved Pin, Rename and Delete into a compact overflow menu.
  - Made full Chat rows selectable in Chat & Inquiry and consolidated row actions into an overflow menu.

### 2.9.2 — Chat & Inquiry category hierarchy restored · 2026-12-01

#### Fixed
- Restored and explicitly styled the Chat & Inquiry category hierarchy, keeping category selection separate from the recent conversation list.
- Reduced Project Details header typography, vertical spacing and workspace-panel padding so the five Project tabs and workspace content move higher on the page.
- Reworked Project Chat selection to load only the selected conversation from a project-scoped endpoint instead of fetching every Chat and transcript on each click.
- Added request sequencing and immediate selected/loading feedback so rapid Chat switches cannot display stale transcripts or appear unresponsive.
- Persisted the last-opened Project Chat asynchronously after the selected transcript is rendered.

#### Added
- Added `GET /v1/projects/{project_id}/chats/{chat_id}` to retrieve one Project-owned Chat and its ordered messages without scanning unrelated conversations.

#### Compatibility
- No database schema changes or migrations.
- Existing Chat records, categories, messages, project associations and local configuration are retained.
- Main Agent routing, Specialist dispatch, Tool permissions and Chat Runtime are unchanged.

### 2.9.1 — Embedded Project Chat inside the Project Workspace · 2026-12-01

#### Added
- Added an embedded Project Chat window inside the Project Workspace. Selecting a Chat loads its persisted transcript without navigating to the standalone Chat & Inquiry page.
- Added in-workspace message composition and continued Main Agent conversations through the existing `/chats/{chat_id}/messages` endpoint, retaining request idempotency.
- Restored the last-opened Project Chat when opening a Project and persisted subsequent Chat selection through the existing project workspace-state endpoint.
- Kept independent Chat histories and the existing New, Rename, Pin and Delete lifecycle actions available in the Project Chat List.
- Added responsive two-pane Project Chat layout, with a stacked layout on narrow screens.

#### Changed
- Completed the five Project tabs: Workspace, Overview, Tasks, Team and Project Prompt. Existing Project Overview, Task, Team Plan and Prompt content now renders in its corresponding tab rather than below the Workspace panel.
- Removed the duplicate `Open Project Chat` action and redundant `Chats` heading/description from Project details.
- Preserved proposal confirmation actions and generated-artifact links in the embedded conversation view.
- Updated frontend package version and README documentation to 2.9.1.

#### Compatibility
- No database schema changes or migrations.
- Reuses the existing Chat, Message, Project workspace-state and Chat action APIs; existing records and local configuration are retained.
- No changes to Main Agent routing, Specialist dispatch, Tool permissions or Chat Runtime.

### 2.9.0 — Project-centric Workspace foundation · 2026-12-01

#### Added
- Introduced the Project-centric Workspace foundation in the Projects area.
- Added project Chat listing with per-Chat message counts and last-opened Chat restoration.
- Added a persisted project workspace-state record for last-opened Chat and a new additive SQLite migration (V009).
- Added Project Dashboard task, completed-task, team, and Chat count metrics.
- Added Project Workspace navigation tabs as the foundation for subsequent V2.9 increments.
- Added project-scoped Chat pin, rename, and delete actions; pinned Chats sort first.

#### Changed
- Opening a Project now restores its last-opened Chat, falling back to the most recently updated Project Chat.
- Creating a new Project Chat remains explicit; opening a Project no longer creates a duplicate empty Chat when one already exists.

#### Notes
- Overview, Tasks, Team, and Project Prompt remain backed by the existing Project detail sections; their full tab relocation is not part of this increment.
- Rich in-workspace message rendering and full tab relocation remain planned for later V2.9 increments.
- Existing databases are upgraded additively. No existing Chat or Message history is deleted.

## 2.8 — Context memory and compaction, Work Modes, initiation routing

### 2.8.8 — Documentation aligned with the implementation; project initiation routing · 2026-12-01

#### Documentation
- Aligned the README files and architecture documentation with the V2.8.8 implementation.
- Documented the actual P0 → P0.5 → P1 → P2 → P3 → P4 → P5 → optional P6 prompt assembly order.
- Clarified implemented versus schema-only Memory capabilities, conditional keyword-based cross-Chat retrieval, rolling-summary/compaction behaviour and per-model token-budget settings.
- Explicitly documented that a standalone Context Recovery Controller and durable restart-safe Specialist queue are not implemented.

#### Fixed
- Fixed Chinese project-initiation phrases such as “做一个项目” and “先做下项目分析工作” failing to activate Proposal planning tools.
- Prevented generic business-project analysis wording from exposing project repository file tools; those tools now require a concrete file, directory, code or application reference.
- Disabled Specialist dispatch-tool exposure during Proposal/initiation planning so Main Agent must prepare the Proposal before any Specialist execution can begin.
- Kept explicit repository/file inspection and direct Project-table creation routes separate from Proposal planning.

### 2.8.7 — Per-turn Work Mode classification: Chat, Project, Temporary Task · 2026-12-01

#### Added
- Introduced per-turn Work Mode classification: Chat, Project and Temporary Task. Modes can change inside one Chat; an existing Project binding alone does not force Project governance.
- Added bounded P5 context fields for the selected Work Mode, current host-local timestamp/time zone and Task identifier.
- Serialized Specialist model execution globally across AgentDispatcher instances with a concurrency limit of one; returned dispatch metadata identifies queued calls and the enforced limit.
- Added Main Agent governance instructions distinguishing temporary work from formal Project lifecycle work and separating queueing, execution, review and completion.
- Added V2.8.7 architecture documentation for Work Modes, Project lifecycle, sequential execution and context/memory boundaries.

#### Notes
- The sequential execution lock is process-local. A durable, restart-safe task queue with persisted execution states remains a subsequent implementation step.
- This release does not yet claim full automatic memory consolidation or a durable end-to-end Project execution queue.

### 2.8.6 — Fix: Ollama HTTP 400 when tool-call arguments were objects · 2026-11-30

#### Fixed
- Fixed Ollama OpenAI-compatible chat requests failing with HTTP 400 when prior assistant tool calls contained `function.arguments` as an object instead of a JSON string.
- Added request-boundary serialization for tool-call arguments while retaining structured arguments in internal execution and persisted chat history.
- Preserved already-serialized argument strings and correctly encoded empty, Unicode, quoted, newline and backslash-containing values.
- Applied serialization to the complete outbound message history, covering restored conversations, compaction/reconstruction and tool-result continuation without mutating stored messages.

### 2.8.5 — Persistent per-model Ollama runtime configuration (2.8.5.0 – 2.8.5.1) · 2026-11-30

- Added persistent per-model Ollama runtime configuration in the local agent state directory.
- Added Target Runtime Context (`num_ctx`), Application Budget, Output Reserve, warning/recovery thresholds, and keep-alive settings per model.
- Added model reload/apply flow with `/api/ps` runtime verification and explicit pending/failure states.
- Main Agent model selection now drives the runtime configuration used by chat requests and Context Monitor.
- Context Monitor initializes from persisted Main Agent model configuration without waiting for an Ollama request.
- Reordered Settings sections: Installed Models appears before Model & Context.
- Corrected input-budget accounting so Application Budget is the input allowance and Output Reserve is additional headroom.

#### Follow-up patches
- **2.8.5.1** — Context Monitor showed zero usage at start

### 2.8.4 — Smaller fixed prompt overhead (P0, P1, Main Agent P2) · 2026-11-30

#### Changed
- Reduced fixed prompt overhead across P0, P1 and Main Agent P2 while retaining safety, governance, project lifecycle, delegation and conversation-continuity requirements.
- Compressed P5 session metadata into a compact single-line representation; kept P6 current user instructions verbatim.
- Reduced P0.5 runtime context to invocation-relevant facts, omitting database table listings and the non-callable capability catalog from every model request. Full runtime snapshot remains available internally.
- Preserved P4 project instructions without truncation because they contain project-specific authoritative requirements.

### 2.8.3 — Durable chat turn request IDs and idempotent replay · 2026-11-30

- Add durable Chat turn request IDs and idempotent replay for completed requests.
- Serialize message execution per Chat within the backend process to prevent overlapping turns from interleaving.
- Persist request lifecycle status and response snapshots in schema V8 without modifying existing Chat messages.
- Generate a unique request ID in the frontend for each new user submission; identical text with a new ID remains a new turn.
- Strengthen Main Agent instructions to prioritize the active User Turn, resolve conversational references against ordered history, and avoid repeating a prior answer when asked what the user previously asked.
- Add regression coverage for duplicate requests, in-progress retries, and concurrent same-Chat submissions.

### 2.8.2 — Repeatable, idempotent manual chat compaction · 2026-11-30

- Make manual chat compaction repeatable and idempotent; report already-minimized and no-savings outcomes without server errors.
- Keep the prior summary when a candidate compaction does not reduce estimated tokens.
- Standardize the Context panel and compaction feedback in English, including the action label “Compact to Minimum”.

### 2.8.1 — Model context metadata separated from the loaded runtime window · 2026-11-30

- Distinguish Ollama model context metadata from the currently loaded runtime context window using `/api/ps`.
- Enforce the detected runtime context window as the request budget ceiling when available.
- Add a three-group Context breakdown: System, Project, and Dynamic.

# Changelog

### 2.8.0 — Context Settings & Monitor Refinement · 2026-11-30

#### Added
- Expanded Context panel with manual current-chat compaction and before/after token estimates.
- Schema V7 tables for per-request token usage, chat compaction history, memory versions, and consolidation job tracking.
- Persisted per-request token statistics when the compatible Ollama endpoint returns usage fields; otherwise records an explicitly marked estimate.

#### Changed
- Added a manual chat compaction endpoint that updates the rolling summary while preserving original chat messages.
- Exposed estimated input token count and configured context budget in the Context panel.

#### Notes
- Runtime context-window discovery/configuration and fully on-demand scoped memory retrieval remain incomplete and require further implementation/validation.

- Keep the Settings navigation control visible while Agents, Tools, and Capabilities content scrolls.
- Add Settings → Model & Context with persistent application token budget, output reserve, warning/recovery thresholds, and Ollama model context metadata lookup via `/api/show`.
- Apply saved application budget and output reserve to subsequent chat requests.
- Replace the context detail count-only emphasis with a progress bar showing the last request estimate plus a live estimate for unsent composer text.
- Rename the manual context action to the compact, typography-matched “压缩” button.
- Keep original chat messages; after compaction, subsequent requests use the updated summary and recalculate their own context estimate.
- Clarify that model metadata context length is not necessarily the active Ollama runtime `num_ctx` window; when Ollama does not expose a limit, the UI does not invent one.

## 2.7 — SQL execution, delegation, conversation memory, database file import

### 2.7.4 — Explicit SQL Execution & Proposal Follow-up Routing

- Execute a single explicitly supplied read-only SQL statement deterministically through `sqlite_query` before model synthesis; include the actual result rows in current-turn evidence and record the query in execution evidence.
- Preserve the SQLite authorizer as the enforcement boundary; explicit SQL parsing accepts read-oriented statement forms only and executes one complete statement.
- Detect structured user replies to a preceding Assistant request for Proposal details and expose `prepare_project_proposal` on that follow-up turn.
- Add prompt guidance so Main Agent treats supplied project name, scope, deliverables and timeline as fulfilment of its prior request, saves a Proposal discussion draft, and does not falsely claim that proposal tools are unavailable.
- Add regression tests for explicit SQL execution, query extraction, and conversational Proposal-detail follow-ups.

#### Documentation and repository packaging

- Updated the English and Chinese README files to describe the V2.7.4 product capabilities, architecture, technology stack, setup and data-handling boundaries; version-by-version changes remain in this changelog.
- Added a dedicated V2.7.4 release note and a release-notes index under `docs/releases/`.
- Included the repository's Apache-2.0 licence in the source package.
- Retained installation, configuration, troubleshooting, architecture, contribution, security, code-of-conduct and roadmap documentation.
- Kept local runtime state, installed dependency directories, databases, logs and user workspace data out of the distributable source archive.

### 2.7.3 — Unified Execution & Temporary Specialist Delegation

- Made Main Agent's execution model independent of Project Governance: requests can be answered directly, executed with registered Tools, or delegated as temporary Specialist work.
- Exposed read-only SQLite query plus `list_recent_chats`, `search_chat_history` and `get_chat_history` tools to Main Agent by default; database modification remains request-scoped and is not enabled for ordinary queries.
- Kept Specialist delegation available alongside database, Project, Proposal and other tool modes instead of suppressing delegation when a tool-oriented intent is detected.
- Separated temporary delegation from formal Project Task dispatch. Temporary work does not require a Project, Proposal, Active Project Prompt or Project execution authorisation and cannot carry a formal task ID.
- Retained governance checks for Project-scoped dispatch: it must reference an existing task in a linked Project and the Project must be execution-authorised.
- Persisted temporary and Project-scoped Specialist dispatch evidence in `sys_execution_evidence` and returned the execution scope with the dispatch result.
- Fixed Specialist Runtime's effective-tool permission reference so the runtime environment can be assembled correctly during actual Agent execution.
- Added regression coverage for Chat history tools, direct-vs-delegated routing, temporary delegation scope and Specialist runtime setup.

### 2.7.2 — Conversation Context Continuity & Memory

- Replaced embedded `chats.json` message storage with normalized SQLite tables: `sys_chats` and `sys_chat_messages`; legacy Chat data is imported once and retained as `chats.json.legacy.bak`.
- Added `sys_chat_summaries` for rolling per-Chat summaries and `sys_memory_items` for global or Project-scoped saved memory, with local API endpoints to create, list and archive curated memory items.
- Removed the fixed 16-message history limit. All unsummarised messages are replayed when they fit the configured context budget; overflow is reported rather than silently truncating history.
- Preserved Assistant `tool_calls`, `tool_call_id`, tool names and tool results in durable history so later turns can replay complete tool interactions.
- Added rolling summary generation through the configured local Ollama model. Original messages remain intact; summaries cover older messages while a recent tail remains verbatim.
- Added relevance-filtered cross-Chat retrieval from prior summaries, short Chat excerpts and active saved memory items. Unrelated Chats are not automatically injected.
- Added context reporting in the Chat response and UI context panel, including history count, summary use, cross-Chat retrieval and estimated token budget.
- Persisted incoming user messages before model execution and retained failed requests with failure metadata instead of deleting the message.
- Added migration v006 and regression tests for per-Chat isolation, legacy migration, long history, tool-call replay, context overflow, summary compaction and cross-Chat retrieval.
- Aligned the macOS launch script and setup documentation with the selected global Python interpreter (`PYTHON_BIN`); Backend dependency installation and startup now use the same interpreter without creating `.venv`.

### 2.7.1 — Main Agent Project Creation Routing

- Added an explicit Main Agent `create_project` management Tool that writes directly to `sys_projects` when the Product Owner requests direct formal Project creation.
- Added read-only `list_project_proposals` Tool support, distinct from the formal Project catalogue.
- Expanded English and Chinese project-management intent detection, including direct Project-table write requests.
- Separated Project creation routing from Proposal drafting and Temporary Workspace creation; project creation alone no longer exposes or triggers Temporary Workspace tools.
- Bound a successfully created Project to the current Chat and persisted execution evidence.
- Kept direct Project creation separate from execution authorisation: no tasks, Agent assignments or execution permissions are created.
- Made Project Prompt initialisation a reported secondary result so a committed Project row is not misreported as a failed database write.
- Added focused routing and database-write regression tests.

### 2.7.0 — Agent Database File Import

- Added a Main Agent tool to import uploaded CSV and JSON files into the application's SQLite database.
- Added migration `v005` and the `sys_data_imports` registry for imported dataset metadata.
- Imported data is written to isolated `user_data_*` tables; system tables are never direct import targets.
- Added guarded `create`, `append`, and `replace` modes. Append requires a matching schema; replace is limited to importer-managed tables.
- Added workspace path validation, file-size/row limits, transactional writes, type inference and identifier preservation.
- Added focused tests for CSV/JSON imports, append/replace, path traversal, table namespacing and leading-zero identifiers.
- Project association, XLSX parsing, preview/mapping UI and data versioning remain out of scope for this release.

## 2.6 — Unified context, workspaces and artifacts; capability/tool permission model

### 2.6.1 — Agent Capability & Tool Permission Separation

- Separated Agent Capability assignments from direct Tool assignments in Agent Management.
- Added a capability-to-tool grant catalog for implemented Specialist capabilities.
- Added effective permission resolution: inherited capability tools plus direct tools, minus explicit denials.
- Applied resolved permissions to Specialist Runtime tool registration.
- Added explicit Deny support for registered API tools and system tools.
- Kept legacy free-text capability labels as descriptive-only notes; they do not grant execution permissions.
- Updated the Capabilities page to show assignability, risk level and granted tools.
- Added regression tests for permission inheritance, direct grants, deny precedence and runtime enforcement.

### 2.6.0 — Unified Context, Workspace & Artifact Management

- Added persisted per-Chat Business Context and APIs to bind Proposal/Project/task context.
- Main Agent receives persisted Business Context from SQLite as runtime context.
- Added Temporary, Project and Global Workspace records and managed directory creation.
- Added Artifact Registry with file checks, SHA-256 checksums, workspace path-containment validation and status transitions.
- Added execution evidence records for context binding and artifact registration.
- Added SQLite schema migration v004; previous migrations remain immutable.
