## V2.22.7.2 — Fix: the data-cleaning Task waited for the driver analysis

### Why
In "咖啡连锁店销售分析与下月预测3" the plan's interface was right (T2 forecast and T4 report read T1's monthly_sales.csv; T3 drivers reads the upload), but execution started with T3. The system's text-based dependency inference ("B waits for A when B's text names a file that only A delivers") read T1's description, which ends with the user's verbatim requirements; they name every file of the project, including drivers.csv, so T1 was made to wait for T3. The inference predates the declared inputs of the step planner and overrode them.

### Fixed
- A Task whose spec lists its input files is not given dependencies from its text; the planner already links each declared input to the Task that writes it. Tasks without declared inputs (older plans, plans written by the Main Agent without inputs) still get them, from their own description without the appended requirement block.
- This runs when a plan is saved and when execution starts or resumes, so a new plan gets the right order. A plan saved before this version keeps the wrong dependency it already has: re-plan it.
- Version is now 2.22.7.2.

## V2.22.7.1 — Fix: "Cancel" while editing the checklist discarded the whole project draft

### Why
On the project confirmation card the user clicked "Edit checklist", then "取消" to leave the editor, and the draft was cancelled (the log shows the turn "取消" at 10:02:57). While the editor was open, the card's own buttons stayed on screen, so there were two buttons labelled "取消": the editor's (close the editor) and the card's (drop the project draft, sent as a chat message, with no confirmation).

### Changed
- While the checklist editor is open, the card's buttons (Confirm and start / Edit checklist / Discard draft) are hidden: the editor's "Save checklist" and "Cancel editing" are the only actions, and Esc also cancels the edit. Cancelling the edit sends nothing and leaves the draft as it was; a line above the editor says so.
- The card's cancel button says what it does ("Discard draft" / "放弃立项") and asks for confirmation first ("Discard this project draft? No project has been created yet; this cannot be undone."). Any card action can carry `confirm_text`.
- The card's hint text names the new button.
- Checked on a real page (Playwright, Chinese and English): editing hides the card buttons; Cancel editing and Esc send no message and bring the buttons back; dismissing the discard confirmation sends nothing; accepting it discards the draft.
- Version is now 2.22.7.1.

## V2.22.7.0 — English by default; answers about results say what was not computed; models must be judgeable

### Why
- Asked for the R² and MSE of a linear regression and a random forest, the Main Agent (2.22.6.0) read the right files, found neither metric, and answered under the heading "R², MSE results" with other numbers, some invented ("1576 yuan per order" was the row count, "23 months" was 24). The search had also matched the requirement code "R2" in the planning notes. A 4B model does not reliably say "not found"; telling it to in a prompt was not enough.
- The random forest was delivered with no accuracy measure at all, and with t as its only feature it cannot extrapolate a trend: nobody noticed, because no step asked whether the result could be judged.
- Replies came out in Chinese while notices were in English: with no language known, the language of the message decided some text and the project's name decided other text.

### Changed
- **Language**: Settings → Language decides, English is the default. "Follow system" uses the language the browser reported (or the backend locale). The language of a message or a project name no longer switches it. Model-facing tool errors that were Chinese are English.
- **find_project_results** gives a verdict per term asked: `found` (with file and line) and `not_found`. Planning notes (.planning/) are not searched; terms match whole words only; common metric names are recognised under their aliases (R² / r2_score / R-squared / coefficient of determination, MSE / mean_squared_error, RMSE, MAE, MAPE, accuracy, F1, AUC, p-value …); requirement codes like "(R2)" or "R1, R2, R3" are not taken for R². A term found only in scripts is reported as "no saved value". When something is missing, the result says so first and forbids giving other numbers in its place.
- **Number check on answers** (`answer_grounding`): in a Project chat turn that read the Project's files, every number in the answer must appear in the tool results or the user's message (rounding, percentages, and differences or ratios of shown values allowed; small integers skipped). Otherwise the answer is rewritten once without tools; numbers still unsupported are flagged at the end, in the configured language.
- **Models must be judgeable**: when a Task produces a model or forecast, its acceptance statements must say how accuracy is measured, on data it was not fitted on, and how compared models are scored alike. Modelling Tasks get a one-page method card (`backend/prompts/reference/model_evaluation.md`, each rule tied to the scikit-learn or statsmodels documentation: metrics, time-ordered splits, split-before-preprocessing, trees cannot extrapolate, seeds, OLS results). QA reads the same card and fails a model or forecast delivered with no accuracy measure on unseen data, saying what to add.
- **Python documentation**: when python_run fails on a wrong argument or attribute, or a library warns that something is deprecated, the result carries the signature and parameters of the function involved, read from the installed version (about 1,500 characters at most). New Specialist tool `lookup_python_api(name)` returns the same; a misspelt name returns the closest existing names.

### Tests
- Language default and per-test Chinese setting (`zh_ui` marker) for tests that check Chinese text.
- Per-term verdicts, requirement codes, aliases, code-only metrics; number check on the real failed answer; rewrite then flag; answers without project file reads left alone; doc attachment for a removed argument; closest names for a misspelling; lookup tool registered; method card content.
- Version is now 2.22.7.0.

## V2.22.6.0 — Questions about a Project's results are answered from its files

### Why
In the Project chat the user asked for the R² and MSE of the linear regression and the random forest. The Main Agent had no tool that reads the Project's deliverables (list/read_project_file read the app's own source tree), so it searched chat history again and again: 16 rounds, 34 minutes, then "This turn reached the tool-call limit … Last completed operation: Project operation failed: ." The answer should have been: here are the values (from file X), or: they were not computed, shall I compute them?

### Added
- Main Agent tools `find_project_results(terms)` (search the Project's CSV/JSON/Markdown/text/HTML/script files for the terms; tables whose header matches come with their first rows; no match = not computed) and `read_project_deliverable(file)` (a CSV/XLSX as columns and first rows, text up to 8000 characters; only files in the Project folder). Both read-only, bound to the Chat's Project.
- Every turn in a Project chat lists the Project's result files (Task, status, QA, files, whether written) with the answer policy: answer from these files and name the file; if a value is not there, say it was not computed and ask whether to compute it; do not start or change Tasks to answer a question; do not search chat history for results.

### Fixed
- A turn that runs out of rounds now makes one last call without tools and answers from what the tools returned (or says what was not found), instead of only "reached the tool-call limit".
- Two refused tool calls in a row (a repeat, a tool that already failed twice, over budget) end the loop the same way; each one used to cost a full inference.
- The "Last completed operation" line is left out when it has no content ("Project operation failed: .").
- The Main Agent's create_project_task_plan schema no longer requires checks (acceptance checks are agreed when a Task starts, since 2.22.5.0).
- Version is now 2.22.6.0 (new capability).

## V2.22.5.4 — Fix: work done before an Ollama crash was called "missing"; Chinese and English mixed in one notice

### Why
Task 2 (trend models and drivers) wrote predictions_data.csv and drivers.csv in attempt 2, then Ollama's runner exited (RemoteProtocolError). After "Continue execution", attempt 4 found both files, ran run_task_checks (PASS: both exist), read them and finished; the system answered "缺少交付物：predictions_data.csv, drivers.csv" because a deliverable counted only when written during the current attempt. Attempt 5 did the same, and the Task was blocked. The notice then read "Execution paused … Reason: Blocked: … (last error: 缺少交付物 …)": the deliverable errors were hard-coded Chinese while the notice followed the language setting.

### Fixed
- The work being judged starts after the last attempt that ended for a reason of the work itself (QA rejected it, a check failed, a file was missing) or after the last reset, not at the current attempt. Attempts that ended on a system fault (dropped connection, Ollama 5xx, runner EOF) do not end it, so files written before such a crash count. Resets (by the user, the Main Agent or a rerun upstream) are now logged as `task.reset_for_rerun`.
- A deliverable that exists but is older than that point is reported as such ("left from before this round; write it again"), both by the final check and by run_task_checks, so the self-check and the final check no longer disagree.
- The deliverable errors and the blocked-task reason ("Blocked: …", "last error") follow the same language as the notice.
- Version is now 2.22.5.4.

## V2.22.5.3 — Fix: one Ollama hiccup failed the whole turn with a raw HTTP error

### Why
A Main Agent turn failed with "HTTPStatusError: Server error '500 Internal Server Error' for url 'http://localhost:11434/api/chat'". Ollama's body said `Post "http://127.0.0.1:50179/v1/completions": EOF`: its model runner process had exited mid-request (usually memory pressure on an 8 GB Mac); Ollama starts a new runner on the next request, and 1.5 s later the model was loaded again. The app never retried any model call, so a recoverable failure ended the turn, and the user saw the raw exception text.

### Fixed
- Every model call (Main Agent, Specialists, QA, planner, drafting: they all go through `ollama_native_chat`) retries a transient failure twice, after 3 s and 10 s, as the OpenAI and Anthropic SDKs do by default: a broken connection, 502/503/504, or a 500 that is not a permanent refusal. Permanent errors (400s, "requires more system memory", unknown model) are not retried, and a request that already streamed text to the user is never repeated. Each retry is logged as `[OLLAMA_RETRY]`.
- If it still fails, the chat shows a plain explanation (the local model stopped, probably memory; send again, progress is kept; or "not enough memory, close some apps") instead of the HTTP exception.
- Tests run without the retry waits.
- Version is now 2.22.5.3.

## V2.22.5.2 — Fix: "重新执行 task1" in chat was refused

### Why
After 2.22.5.1 fixed the wrong column check, the user asked in chat to re-run Task 1 (blocked after QA rejected it three times on that check). The Main Agent called update_project_task with reset_for_rerun, and the tool refused: "QA rejected the latest result … would fail the same way. Change something first". That guard exists to stop the backend's own recovery turns from re-queuing an unchanged Task in a loop; it cannot see that the cause was fixed outside the Task, and it also overruled an explicit request from the user.

### Fixed
- The guard applies only to turns the backend started (recovery). In a turn the user started, the Task is reset and re-run as asked, and the tool result carries a note: it last failed because …, and may fail the same way if nothing outside the Task changed.
- Unchanged: the Tasks page edit dialog ("reset to Not started and run again") already re-runs a Task without changes.
- Version is now 2.22.5.2.

## V2.22.5.1 — Fix: a column called "A" was required, and the Specialist added one to pass

### Why
First real run of 2.22.5.0: planning took 5.6 min (4 Tasks). Task 1 passed the system checks, then QA failed it: monthly_sales.csv started with a column "A". The output description began "A CSV file with exactly 24 rows containing columns: month (…), t (…), …". The derived column check took the first word of every comma part of the whole sentence, so it required "A"; the self-check failed with "missing A", and the Specialist renamed a column to "A" to pass. QA caught it, and the rework hit the same check again.

### Fixed
- Column names come from the interface's explicit list, now kept on each output (`outputs[].columns`), or else only from the names after a "columns:" / "列：" label, with parenthesised notes removed. Free prose without such a label gives no column check.
- The planner keeps the interface's columns on every output; the Specialist sees them next to the description.
- Version is now 2.22.5.1.

## V2.22.5.0 — Planning decides what is delivered; "done" is agreed when the data is known

### Why
2.22.4.x kept tightening the planner for one project: every plan was refused because the 4B model could not write acceptance checks with exact files, columns and ranges at planning time, before anyone had looked at the data. The published practice points the other way: Anthropic's planner specifies deliverables and leaves technical details to the agents ("errors in the spec would cascade"), agrees on "done" right before each piece of work, judges the outcome, and prefers heuristics to rigid rules; OpenAI adds guardrails from observed failures and hands over to a human after repeated failure. 2.22.4.3 (per-type check schemas) is withdrawn and not needed.

### Changed
- **Planner**: think (prose) → interface (Tasks, dependencies, files) → one short brief per Task (goal, description, suggested approach, expected contents of each output, key choices, out of scope, done when). No checks, no rewrite rounds. A brief that fails or comes back empty never blocks: the interface summary stands in. The thinking prompt asks for heuristics, not exact technical details.
- **Plan rules** (`task_spec.PLAN_RULES`): every rule has a name, `blocking`, `scope` (universal / data / modelling / report) and `origin` (the failure that added it). Only universal rules that make a plan impossible to run block it: a Task with no output, an input nobody provides, an input said to come from a Task that does not write it. The others (vague method, vague output contents, no data check, no result check for a model, missing seed, wrong tool for a report, counts that do not match the data, checks the system cannot run) become `planning_notes` on the Task; unrunnable checks are dropped. New rules start as notes.
- **Agree on done** (`propose_acceptance` tool): after reading its inputs and before the work, the Specialist states 2-5 plain acceptance criteria and may add catalogue checks. The system validates them against the real files; any it cannot run are dropped with the reason (never blocking). Calling again replaces the earlier proposal. The checks run with the derived ones (`acceptance_checks`).
- **Specialist prompt**: the plan's method is a "suggested approach (adapt it when the real data calls for it)"; acceptance criteria and plan-review notes are shown; the catalogue comes with the "agree on done" step.
- **QA** judges the outcome too: task_goal, acceptance_criteria (and whether they were strong enough), planning_notes. Missing structured checks are not a fail by themselves.
- The Main Agent planning prompt no longer asks for checks.

### Tests
- New `test_general_planning_v22500.py`: an Excel clean-up, a document summary, a classification model and a multi-file merge are planned with no checks and all save; a plan reading a file nobody has is refused with the reason; plan rules are labelled and only universal rules block; propose_acceptance keeps the valid check, drops two broken ones with notes, and a second call replaces the first.
- Planner and task-spec tests updated to the new rules.
- Version is now 2.22.5.0 (new behaviour, third number).

## V2.22.4.2 — Fix: every planned check was rejected, so the step planner could never finish

### Why
First real run of the step planner (qwen3.5:4b): thinking 10 min, interface 2 min (6 Tasks), six contracts about 1 min each, all fine. Then the system check rejected 5 of 6 Tasks with "check N: row_count needs 'file'", "column_range needs 'from'", … The contract schema listed only `type` for a check, and Ollama's structured output only generates listed properties, so the model could not write a check's parameters in any round.

### Fixed
- The contract schema lists every check parameter of the catalogue (file, column, from, to, source_file, value, …) with its type; the code still decides which are required. The contract rules tell the model to fill every required parameter its catalogue line names.
- `clean_check` keeps only the parameters of the check's own type and drops empty values ("sheet": "", "where": {}) that a schema-constrained model may fill in.
- False alarm "says 24 rows, but the data has 1576 rows": a monthly table may have one row per month of the data, or one more for the forecast month.
- Version is now 2.22.4.2.

## V2.22.4.1 — Fix: the test suite used the local Ollama and froze the machine

### Why
Running `pytest backend/tests` on a machine with Ollama running sent real requests to it: about a thousand /api/ps polls, model preloads with a 26,624-token context and some inference, from tests whose model calls were not all mocked. The 4B model kept loading and the machine became unusable while the tests ran.

### Fixed
- `backend/tests/conftest.py` points OLLAMA_BASE_URL at a closed local port before any backend module is imported (every model URL in the backend is read from it), so no test can reach the real Ollama. LOCAL_AGENT_TEST_OLLAMA_URL overrides it when a test run should use a model on purpose.
- Checked with a live fake Ollama on port 11434 during the whole suite: 0 requests (before: ~1,100). The suite also runs about 3.5× faster with a server present.
- Version is now 2.22.4.1.

## V2.22.4.0 — Task planning in steps: think → interface → one contract per Task → system check

### Why
Planning "咖啡连锁店销售分析与下月预测2" ran 30 minutes and ended with no Tasks, and "重新规划" did the same in 18 minutes. The Main Agent had to write the whole plan (≈4,000 tokens of JSON for six Tasks with full contracts) in one reply: the round with Thinking produced nothing, a missing JSON comma threw the whole plan away, a valid plan was refused for problems in three Tasks and had to be rewritten in full, and every retry appended the failed plan to the conversation until the 26,624-token context left 424 tokens for the answer.

### New: backend/services/planner.py
1. **Think** (Thinking on, prose, its own 12,000-token budget): the plan in plain English — the Tasks, what each reads and writes (with columns), the method and the choices that change the numbers, how each is checked, which requirements it delivers. An empty reply is asked again with Thinking kept.
2. **Interface** (JSON schema): the Tasks' keys, names, dependencies, input files and output files with columns. Checked by code: unique keys and files, known dependencies, and every input is uploaded data or another Task's output; a problem is sent back once as a correction.
3. **Contracts** (JSON schema, one call per Task): each Task's contract is written from the same short context — the plan prose, the interface, the data facts, the check catalogue and the rules (result checks for modelling Tasks, outputs with contents, seeds for random methods, report_build for PDF/HTML). No Task sees another's contract, so the context does not grow and one Task's mistake does not spread.
4. **Check** (code): the plan is validated without saving (`project_api.plan_problems`); only Tasks with problems are written again, in fresh calls that carry just their problems, up to 3 rounds. Then the plan is saved through the same path as the Main Agent's tool and execution starts.
- The plan prose is kept in the project folder (`.planning/plan.md`).
- Used for a newly confirmed project and for "重新规划 / replan / plan the tasks" in a project chat (with no Tasks yet, or explicitly "重新…"). If no valid plan comes out, the reply says why and keeps the project; it no longer falls back to the one-reply plan.

### Fixed
- A report Task that mentions a forecast was treated as a modelling Task and asked for a result check it cannot have; the rule now applies only to Tasks that write data files.
- Planning sees the data facts (rows, columns, months) of inputs confirmed on the project card.
- The plan-saving logic used by the Main Agent's tool is shared with the planner (`_persist_task_plan`).
- Version is now 2.22.4.0.

## V2.22.3.0 — Input files are found by name, checked, and confirmed before the project starts

### Why
The user names files ("coffee_sales_2024-11_2026-10.csv"); the system only used files attached in the project's own chat. A file uploaded in an earlier chat (and listed in the resource registry under the same name) was not found, a second upload of the same file was stored as "… (2).csv" and copied into the project under that name, and nothing stopped a project from starting without its data — a Specialist could then invent the data.

### Added (backend/services/input_resolver.py)
- **Lookup by name**, in order, stopping at the first place that has the file: this chat's attachments → the project's folder → every earlier upload → the resource registry → the workspace folders the user authorised (Settings › project folder, plus LOCAL_AGENT_INPUT_SEARCH_ROOTS). Hidden and tool folders are skipped; the walk is bounded.
- **Matching**: the exact name first ("name (2).csv" counts as the same name: the suffix is the system's own rename), then the same name in another letter case. A similar name is never used without the user's confirmation.
- **Content check**: size, rows, columns (CSV) or sheets (Excel), and a SHA-256 hash; copies with the same hash are one file.
- **Choice**: several different files with the name → the one attached in this chat wins; otherwise the card lists them and the user replies with a number ("1", "用第 2 个").

### Project card and start
- The card has an **Input data / 输入数据** section: ✓ found (source, date, size, rows, columns), ? choose or confirm (numbered), ✗ not found — "please upload this file to this chat".
- **Confirm is blocked while any input is missing or undecided**: the reply says what to upload or choose and shows the card again. Uploading the file with a short note re-checks it at once ("收到文件，核对结果如下").
- Inputs come from three places: the files named as data in the request, the drafting call's new `inputs` field, and every file attached in the chat. An input is never listed as a deliverable. "生成 … 数据 raw_sales.csv" (data the project makes) is not mistaken for an input.
- **On confirm, each input is copied into the project folder under the user's file name**, registered and bound to the project as an input; planning and every Specialist read that exact file. Uploads stored as "x (2).csv" are also copied as "x.csv".

### Uploads
- **The same file uploaded again is reused** (same name and same content hash) instead of creating "name (2).csv". A different file with the same name is still kept separately.
- The Main Agent's "latest CSV" tool is described as for "the latest CSV" only; when the user names a file it looks for that name.
- Version is now 2.22.3.0.

## V2.22.2.3 — Fix: a change request was answered with a promise instead of a revised draft

### Why
On 2.22.2.2 the drafting call worked as designed in speed (1,418 prompt tokens) and understood the change ("use linear regression and random forest; later tasks and outputs cover both"), but it chose action "reply" and answered "I will revise the draft to include both … models" — and the draft stayed as it was. The schema let the model choose between replying and proposing.

### Fixed
- The code decides, not the model: only a question (ends with ?/？ or 吗/呢, or starts with a question word) may be answered with a reply. Any other message must come back as the complete draft: the schema then allows only action "propose" with name, objective, deliverables and requirements, and the prompt says "this message is a request, not a question … do not describe what you will do; do it". A reply returned anyway is refused and the general turn follows.
- num_predict for the drafting call raised to 3072 so a long revised checklist is not cut off.
- Regression test with the exact message and the exact reply from the real run. Version is now 2.22.2.3.

## V2.22.2.2 — Fix: tests reached the real Ollama; start script gave up after 3 s; project text in English

### Fixed
- Five quick-project tests failed on a machine with Ollama running: the new drafting call (2.22.2.1) was not mocked in the older tests and went to the real model (which, incidentally, drafted correctly). Every chat-turn test now blocks that call by default, and patches are undone in reverse order. Checked here against a live fake Ollama on port 11434: no drafting request reaches it.
- START_LOCAL_AGENT.command waited a fixed 3 seconds and then reported "后端未能启动" although the backend came up a moment later. It now waits up to 60 seconds for each port.
- The project name, objective and checklist that the drafting call writes are now in English by default (translated faithfully; file names, column names, category values such as 社区/堂食, numbers and units kept as written), and the planning instruction asks for English task names and descriptions. LOCAL_AGENT_PROJECT_TEXT_LANGUAGE=user keeps the user's language. The card's labels still follow the display language.
- Version is now 2.22.2.2.

## V2.22.2.1 — Fix: the project card was still the keyword draft (the model did not draft it)

### Why
On 2.22.2.0 the first request in a new chat did reach the model, but as a full Main Agent turn: about 10,600 prompt tokens and 22 tools, including older project-governance rules. qwen3.5:4b spent 103 s and answered "请问您是否授权创建正式 Project？优先级？截止日期？" without calling propose_project, so the fallback keyword draft was shown — the same card as before (project name as R1, run-on items).

### Fixed
- **A focused drafting call** handles project requests and every change to a pending draft before the general turn: a short dedicated prompt (about 2,000 characters instead of 10,000+ tokens), no tools, and a JSON schema the model must fill (Ollama structured output). It returns either a complete draft or a short reply (for a question). The prompt spells out the rules: split run-on text into one checkable item per requirement, copy numbers, files, columns and baselines exactly, keep the project name and data description out of the checklist, deliverables are outputs only, and a change rewrites the affected items in place and updates everything it touches.
- A question about the draft is answered and the card is shown again unchanged; a revision that changes nothing says so.
- If the drafting call fails or returns unusable JSON, the general Main Agent turn runs as in 2.22.2.0, then the marked fallbacks.
- Logs: `[QUICK_PROJECT] drafting call created/revised the draft … requirements=N`, or why it fell back.
- Version is now 2.22.2.1.

## V2.22.2.0 — Project start: the Main Agent understands the request and every change

### Why
Starting "咖啡连锁店销售分析与下月预测2", the user asked to change R5 to use both linear regression and random forest, with the later tasks and outputs covering both. The card came back instantly with the sentence appended as R13, "Additional requirement: …" glued to the goal, R5, the report and the QA unchanged, and no new outputs. No model saw the message: while a draft was pending, every message went through a regex edit (`delete Rn`, `Rn → …`, else append). The first card had the same root cause: a keyword fast path copied the message as the goal, listed the project name as R1 and the input CSV as a deliverable.

### Changed
- **A change to a pending draft goes to the Main Agent.** It sees the current draft and calls propose_project with the complete revised draft: the affected items are rewritten in place, and everything the change touches is updated (for the random forest: the forecast requirement, the outputs, the report and the QA). A question about the draft is answered without changing it.
- **The card shows what changed**: "本次修改 / Changes in this version" lists changed, added and removed requirements, deliverables and the name.
- **The first project request also goes to the Main Agent.** The keyword fast path is off by default (LOCAL_AGENT_QUICK_PROJECT_FAST_PATH=1 turns it back on).
- Deterministic handling is kept only where the meaning is exact: Confirm, Cancel, "no playbook", the checklist editor's full replacement, and a bare "删除 R3 / remove R3". "R5 改为 …" now goes to the Main Agent too, because a replacement can affect other items.
- **Fallbacks keep the flow from dead-ending**: if the model answers without a draft, a first request gets the keyword draft, and a change is added as a new item with a note on the card saying the model did not revise the draft (questions are left alone).
- **Input files are not deliverables**: a file the user supplies ("数据是附件 x.csv", "data is in …") or attaches is kept out of the deliverables, and stays out through later revisions. The tool description and the planning instructions say the same; the project name is not a requirement.
- Tests that relied on the instant keyword card keep it via a test fixture; new tests cover the default model-first flow with the exact random-forest conversation. Version is now 2.22.2.0.

## V2.22.1.0 — Progress decides, the clock is only a ceiling

### Why
A fixed 30-minute limit judged every Specialist attempt the same way. Of 200 recorded jobs, 113 succeeded (median 6.8 min, 90% under 14.4 min, longest 27.7 min), while 39 (about 20%) ended on the time or round limit. Those were two different situations treated alike: coffee T5 kept switching PDF libraries and hitting the same missing module — stuck, it should have stopped early and changed approach; coffee T6 kept moving and had written its report, but the clock ran out — it should have been allowed to finish. A timeout also threw away everything the attempt had learned.

### Stuck detection (new: backend/agents/progress.py)
- Every tool call of a Specialist attempt is recorded with its progress signals: a file in artifacts/ created or changed, run_task_checks with fewer failures (or all passing), a tool succeeding after an error. Reading files is information gathering and counts neither way.
- The attempt is **stopped early as stuck** when the same error comes back (a missing module twice, any other error three times — line numbers and tool names ignored), when five actions in a row fail with no progress, or when six actions in a row produce nothing new. The error says why and what to avoid; failure kind `stalled`.

### Continue instead of restart
- When the round or time budget runs out **while the work is still moving** (progress among the last four actions), the system saves a checkpoint and continues the same attempt once with half the budget again. The model then sees the task, a checkpoint note (files read, files written, last script output, last check result, errors not to repeat, the next step) and what follows — not the old rounds, which also makes each round faster.
- If it runs out again, or ran out without progress, the attempt fails as `budget_exhausted` and its progress is saved. **The next attempt starts from it** ("PREVIOUS ATTEMPT RAN OUT OF BUDGET / GOT STUCK — files it wrote, its last checks, errors to avoid").
- 2.22.0.2's rule stays: files written and self-checked before the budget ran out are taken as the result.

### Budgets follow the Task's size
- New contract field **effort**: small / medium / large. Medium uses the configured budget (12 rounds, 30 minutes by default); small gets two thirds, large one and a half times. The planner sets it; the task editor can change it.
- The time limit is now only a ceiling; stopping is decided by progress.

### Recovery and interface
- The recovery table has rows for `stalled` (change the method using the reason given) and `budget_exhausted` (raise effort or split the Task); the recovery message classifies these failures.
- Task details show the effort, and the QA & Tests tab shows the last attempt's progress checkpoint: stuck reason, files written, errors.

### Evals
- New layer L3: execution trajectories replayed through the tracker — the real T5 (stuck) and T6 (slow but finishing) runs plus six patterns (fixing one check at a time, the same error on different lines, scripts that never write, many reads then work, different errors then success, a streak of failures). The first run caught a flaw (the same KeyError from two tools counted as two errors), fixed before release. 43 cases in total, 0 missed, 0 false alarms.
- Version is now 2.22.1.0.

## V2.22.0.2 — Fix: the final QA Task failed although it wrote its report (coffee T6)

### Why
T6 (check every deliverable, write qa_report.txt) wrote qa_report.txt and its own contract check passed, yet it failed twice:
- Attempt 1: the plan listed the files it checks (data_quality.md, monthly_sales.csv, … made by T1–T5) as T6's deliverables, and the system required T6 itself to have written them in this run: "缺少交付物 …".
- Attempt 2: it rewrote qa_report.txt, run_task_checks passed, it read the report back and then hit the 30-minute budget before its final message. The finished work was thrown away.

### Fixed
- A file that another Task of the Project produces (its deliverables or spec outputs) is an input of this Task, not a deliverable it must rewrite. Only the files the Task makes itself must be new. A Task whose every listed file comes from other Tasks still has to refresh them, as before.
- When a Specialist runs out of time or tool-call rounds **after** writing every deliverable and its own run_task_checks passed after the last write, the files are taken as the result: the deliverable checks and the contract run as usual, and QA reviews if the Task needs it. Without a passing self-check after the last write it stays a failure.
- Version is now 2.22.0.2.

## V2.22.0.1 — Fix: a PDF report with a chart could not be built (coffee T5 failed six times)

### Why
On 2.22.0.0 the coffee project's T5 (sales_report.pdf with a trend chart) failed six attempts. The contract check did its job — every PDF the Specialist produced had no chart — but the Specialist had no way to make one: it tried pypdf (which cannot draw), PyMuPDF/fitz (not installed) and hand-written PDF bytes, and ran out of time or rounds each time. The Task description also told it to use excel_report_from_csv, which writes only .xlsx.

### Fixed
- **New tool report_build** for Specialists: the report body as Markdown (## sections, paragraphs, bullets, **bold**, `![caption](chart.png)`, pipe tables, `[[table: file.csv]]`) becomes a PDF or HTML file with the charts embedded. Chinese text uses an embedded TrueType font when the system has one (Arial Unicode or STHeiti on macOS, Microsoft YaHei/SimHei on Windows, WenQuanYi on Linux; or REPORT_FONT_PATH), otherwise a standard CID font. Missing images, wrong file types and empty text get a message that says what to do.
- A Task that delivers a PDF/HTML report is told the steps: save charts as PNG with python_run, then report_build; not pypdf or fitz; excel_report_from_csv writes only .xlsx even if the description mentions it. The Specialist rules say the same.
- A failed chart check now says how to fix it (save the chart as PNG and use report_build).
- A chart drawn with vector paths (matplotlib saved as PDF) now counts as a chart; a blank or text-only page still does not.
- Planning: a Task that names excel_report_from_csv, export_tables_to_excel or excel_create_workbook while its outputs are not .xlsx is sent back with the fix. The planning prompt says how report Tasks are built.
- Evals: four PDF report cases (report_build, matplotlib vector chart, no chart, wrong number in the report). 35 cases, 0 missed, 0 false alarms.
- Version is now 2.22.0.1.

## V2.22.0.0 — Refactor: Task contracts, system checks, QA as method review, failure kinds, evals

### Why
The coffee-chain project showed that "QA re-runs the work and compares numbers" is the wrong design: results legitimately vary, a small model's recompute script fails for its own reasons, and every such failure paused the project. This release follows the pattern used by Anthropic and OpenAI for agent systems: code controls the flow, each Task carries a contract agreed before it runs, the system checks what code can check, and the model reviews only what needs judgement. The coffee project is shelved; it is now an eval case.

### Planning: every Task has a contract
- The specification fields are now goal, inputs, method, **pinned_choices** (every choice that changes the numbers: missing values, baselines, time range, filters, split, seed), outputs, out_of_scope, **checks**, **review_points** and **reproducibility** (exact / tolerance / stochastic).
- **checks are structured** and come from a fixed catalogue the system can run (file_exists, columns, row_count, image_count, column_range, value_between, column_between, sum_equals, formula_equals, value_appears_in, values_exclude, plausible_range, recompute_aggregate, recompute_trend, recompute_ols). The catalogue is in the planning tool description. Prose checks are kept as review points.
- Plan validation checks each planned check against the outputs, the readable files and the uploaded data's real column names. A Task that writes data (csv/xlsx/json) must have at least one check that proves its numbers; a model or forecast Task needs a result check; a stochastic Task must name its seed.
- Some checks are derived automatically: every output exists, columns listed in must_contain, "t from 1 to N", charts in report files.
- **key_numbers is removed**, with the model-written recompute script, its retries and its rules.

### Execution: the Specialist checks its own work
- New tool **run_task_checks**: the Specialist runs its Task's contract on the files it wrote, sees expected vs actual for each failure, fixes and re-runs. The instruction asks it to do this before finishing.
- The Specialist sees how pandas will read each input CSV (column types, date columns and how to make calendar months).
- After every attempt **the system runs the contract (L1)**. A failed check is rework with the expected and actual values (failure kind deliverable_defect). A check the system could not run is recorded as unverified and never held against the work. Results are kept in the new table `sys_task_check_results`.

### QA: review, not a re-run
- QA gets the contract check results, **the Specialist's script with line numbers**, the review points and the pinned choices. Its job is method review (raw data used? right grouping and time unit? baselines and pinned choices followed? forbidden fields?), the review points, the user's requirements and plausibility. It does not re-measure what the system checked.
- QA answers each review point **pass / fail / unknown**. A fail with evidence (a script line or value) is a defect; unknown, or a fail without evidence, changes nothing and stays visible.
- The evidence-grounding rules from 2.21.1.0 stay (a pass without opening the files, or with evidence not in any tool result, is not accepted).

### Failure handling and guardrails
- Every QA review records a **failure kind**: deliverable_defect, qa_incomplete, system_fault (new column on `sys_task_quality_reviews`).
- If QA cannot reach a verdict twice and every planned contract check passed, the Task **passes on the system's checks**, marked "method review not done" (unverified) — no pause. Without passing checks the user decides, as before.
- **Resetting a Task to run again resets every Task downstream of it** that had already run (they used its old output). The result lists them (downstream_reset).
- After update_project_task and assign_task_agent the Main Agent gets the Task read back from the database (name, status, QA status, assignee) to confirm it changed the right Task.
- The recovery guide is a decision table by failure kind; the recovery message names the failure kind.

### Evals
- New `backend/evals`: a fixed coffee-chain dataset, correct deliverables, and deliverables with the defects seen in real runs (month-of-year grouping, t from 0, dropped rows, wrong time index, inconsistent or implausible forecast, mislabelled coefficients, baseline rows, forbidden features, wrong baseline, invented report numbers, missing charts, missing files) plus correct variants written differently (Chinese month labels, rounding, statsmodels names, no intercept row). Also QA verdict-rule cases.
- Run `python -m backend.evals.run --verbose`. It prints the missed-defect and false-alarm rates; the test suite fails if either is above zero. Current: 31 cases, 0 missed, 0 false alarms.

### Interface
- Task details show fixed choices, contract checks (in the system's wording), review points and reproducibility; the QA & Tests tab shows the latest contract check table (pass / fail / unverified with expected and actual) and the failure kind of each review.
- The task editor edits fixed choices, contract checks (one JSON check per line; plain lines become review points), review points and reproducibility. The key-numbers field is gone.

### Upgrade notes
- Migration v028 adds `sys_task_check_results` and `sys_task_quality_reviews.failure_kind`; it runs on start.
- Existing Tasks with key_numbers keep running; the field is ignored. Plans made from now on use structured checks.
- Version is now 2.22.0.0.

## V2.21.1.4 — Fix: the recompute script kept failing on dates; the QA Agent was made a Task's executor

### Fixed
- **Recompute scripts get the help a small model needs.** In the coffee-chain test project T2 and T3 were now right (24 months; forecast 6,750.89), but T3 was put on hold: the system's recompute script used `.dt` on `order_date`, which `read_csv` leaves as text, and the retry repeated the same mistake. Now:
  - the script writer sees each raw CSV column's type as pandas reads it (`int`, `float`, `text`, `text (date)`) and, for date columns, how to convert them and how to make calendar months numbered 1..N;
  - a failed script is retried with the exception and the failing line first (e.g. `AttributeError: Can only use .dt accessor with datetimelike values` / `line 6: …`), not only the end of a long traceback;
  - up to 3 attempts instead of 2.
- **The QA Agent cannot be made the executor of a work Task.** After a QA failure the Main Agent assigned the QA Agent to the T4 regression; a Task the QA Agent runs drops its own QA, so T4 would have run with no QA at all. `assign_task_agent` (and the assign API) now refuse to make the QA Agent the primary executor of a Task whose name/goal is not QA work (QA, verify, validate, acceptance, 验收, 质检, 核对…), with a message telling the Main Agent to fix the Task and reset it instead. Plan-time assignment of final QA Tasks is unchanged.
- When a Specialist takes over a Task the QA Agent was running, the Task's QA requirement is switched back on.
- Version is now 2.21.1.4.

## V2.21.1.3 — Fix: the system's recompute script was refused for a file named in a comment

### Fixed
- In the coffee-chain test project T4 was put on hold again. The system's recompute script read only the raw CSV and printed `KEY 1: 15`, but a comment said "producing drivers.csv which we are NOT allowed to do". The script check looked for file names anywhere in the text, so the script was refused twice as "opens drivers.csv". File names (and write calls) are now looked for in the code without its `#` comments, for the system's script and for QA's own scripts.
- `KEY <n>: <number>` lines printed before a later error now count when every key number has one (the same script crashed afterwards on extra work nobody asked for). A script that fails before printing them is still retried.
- The recompute instructions now say to compute only the key numbers, not rebuild the Task's deliverables or fit models a key number does not need.
- Version is now 2.21.1.3.

## V2.21.1.2 — Fix: wrong results passed QA (key numbers recomputed from the deliverable)

### Why
In the coffee-chain test project on 2.21.1.1, three wrong deliverables passed or were stopped for the wrong reason:
- T2 `monthly_sales.csv` had t = 1..12 (two years merged by month name) although the specification said t from 1 to 24.
- T3 forecast was 12,878.73 instead of about 6,750.89, and passed. QA's script opened the raw CSV, printed its columns, then "recomputed" the forecast from the Specialist's own forecast file; the value matched and the key-number check accepted it.
- T4 `drivers.csv` had the right coefficients attached to the wrong variable names. QA compared the file with statistics of itself; the Task was only stopped because QA left `recomputed` empty, and the project was put on hold.

### Fixed
- **The system recomputes key numbers itself.** After a QA pass, every key number that QA did not recompute from the raw data alone is recomputed by the system: one narrow model call writes a short script, the system checks it (it must read the user's raw files and nothing else, and write nothing), runs it, and reads `KEY <n>: <number>` lines. A refused or failing script is retried once with the reason. The values and script are in the `task.qa_verification` log (`system_recompute`) and `[QA_RECOMPUTE]` log lines. QA no longer has to fill `recomputed` for a Task to pass.
- **QA's own recompute counts only from a raw-data-only script.** A QA script that also opens any deliverable or other output file is not a recompute.
- **The delivered value is found by the system.** The recomputed value must agree (within the tolerance) with a number in the deliverables (CSV, Excel, JSON, Markdown, PDF, Word text). If none agrees, the Task fails with the recomputed value; if QA reported a delivered value, the finding shows both numbers.
- **t range check.** When an output's `must_contain` or an acceptance check says "t from 1 to N", "t = 1..N" or "t 是 1 到 N", the t column of that CSV/Excel file must be exactly 1..N; a check that names no file applies to the Task's only table with a t column and only asks that 1..N be covered (a forecast file with t = 1..25 satisfies "from t=1..24"). The Task goes back before QA with the exact numbers.
- **Model results rule for QA.** QA is told never to verify a deliverable against statistics of itself, and to refit a coefficient table from the raw data with named terms and compare each row's variable name and coefficient.
- Key numbers are now filtered after the user's input files are known (2.21.1.1 filtered them before, so a "how" naming the raw file could be skipped by mistake).
- Numbers in CSV text such as `25,6751.2` are no longer read as the thousands-grouped 25,675.
- Version is now 2.21.1.2.

## V2.21.1.1 — Fix: unusable key numbers paused a project; a plan sent as a string was "more than 100 tasks"

### Fixed
- **Key numbers.** In the coffee-chain test project the planner gave every Task key numbers such as "data quality metrics", "monthly totals", "regression_coefficients", "p_values_for_coefficients", "predicted value from forecast_2026_11.csv" and "file_validation_check". QA cannot recompute a group of numbers (or a check) as one value, so the correct data check T1 was judged "not proven" twice and the project was put on hold.
  - Planning: a key number is now only accepted on a modelling/forecast Task, must be ONE number (names such as metrics, coefficients, p-values, totals, check, validation, 指标, 所有 are refused), must be computed from the uploaded data (not read from another Task's output file), and at most 3 per Task. The planner gets the exact reason and fixes the plan.
  - QA time: key numbers that break these rules are skipped (not asked of QA) and listed as `key_numbers_skipped` in the `task.qa_verification` log. Plans made with 2.21.1.0 continue without editing.
  - `process.task_planning` default prompt: key_numbers only for modelling/forecast Tasks, one number each.
- **Task plan as a JSON string.** When the model sent `tasks` as a JSON string, its character count was compared with 100 and the plan was refused with "单次 Task Plan 最多支持 100 个任务". `tasks` and `dependencies` given as JSON strings are now read as lists; a string that is not valid JSON gets a clear error naming the problem.
- Version is now 2.21.1.1.

## V2.21.1.0 — QA correctness: the system checks QA's verdict instead of believing it

### Why
In the retail sales test project every Task "passed", but an independent check found: the forecast was 13,839 NZD instead of about 20,605 (time measured in days, not month index 1–22; R² does not notice), the PDF report had no chart although QA wrote "chart inserted", and a 4B QA thought a complete `pdf_read_text` result had been cut off. QA's words were taken as facts.

### Added
- **Evidence is checked against QA's own tool results.** After every QA run the system reads QA's tool calls from the stored transcript. Every number, date and file name in an evidence line must appear in something QA actually received (tool results, system checks/facts, the requirements, the Task text); rounding and "约 2.06万" are allowed. A line that names something no tool returned is voided and listed under findings as "作废证据". A claim that a chart/image is present is checked against the image count measured by code.
- **A pass must be proven.** A pass is not accepted (the check re-runs once, with the reason) when QA made no successful tool call, never opened a deliverable (CSV/Excel files the system already measured count as opened), cited voided evidence, or did not recompute the key numbers.
- **Key numbers are recomputed independently.** A Task specification can list `key_numbers` (name, how to compute it from the raw data, tolerance, default 1%). QA reads the delivered value from the deliverable and recomputes it with its own short script from the user's input files, and reports both in `recomputed`. The system compares them itself: a difference beyond the tolerance fails the Task with both numbers in the finding. A recomputed value that did not appear in the output of a QA script that read the raw data, or a delivered value no tool showed, does not count. The planner must list key numbers for a modelling/forecast Task; the Specialist sees them in its specification and is told to print them.
- **Programmatic checks before QA.** Deliverables are now also measured when they are PDF (pages, text length, embedded images), Word (paragraphs, images), Excel (images/charts), HTML and notebooks (images). Against the specification: an output whose `must_contain` asks for a chart but contains 0 images, listed columns missing from a CSV/Excel header, and an acceptance check with an explicit row count ("has 22 rows") that does not match send the Task back before QA, with the exact problem.
- **Key numbers on the Task page.** Task details show "Key numbers (QA recomputes)", and the Edit form has a Key numbers field (`name | how | tolerance`). Saving the form no longer drops them.
- Each QA run writes a `task.qa_verification` activity log entry: original and final decision, grounded/voided evidence, files opened, key-number results, image count.

### Changed
- **Verdict rules.** `blocked` is only for a deliverable QA could not open or read. When QA says blocked but read every deliverable and names a concrete defect, it is treated as fail. "Could not verify" findings stay blocked.
- **Wrong format is rewritten, not discarded.** A QA reply that is not the required JSON is sent back to the QA model once (no tools) to be rewritten in the format; only if that also fails does it count as no verdict.
- **No deliverable, no QA.** A Specialist reply that wrote no file at all (also for Tasks that name no file) is rework; QA is not run for a Task with no file to check.
- The second QA run of the same result is told why the first was not accepted (`previous_qa_problem`).
- `pdf_read_text` now says `complete: true` and "This is ALL the text of the PDF: N page(s), N characters in total. Nothing is cut off. / 这是 PDF 的全部文字…" when nothing was cut, and "PARTIAL: …" when it was.
- Default prompts `process.qa_review`, `process.qa_rules` and `process.task_planning` updated (evidence, blocked rule, `recomputed`, `key_numbers`). If you edited them on the Prompts page, it shows "default updated"; the rules the system depends on are also added by code, so edited prompts still work.
- Version is now 2.21.1.0.

## V2.21.0.0 — Task specifications: plans a Specialist can carry out; edit Tasks on the page or in chat

### Why
In a test project four of six Tasks had to be rewritten by hand before a Specialist could do them. The planning prompt asked for a "short description" and a "concise" plan, and the plan tool only had name, description, deliverables and completion criteria: there was nowhere to say which file and columns to read, how to do the work, what earlier Tasks produce, what the output must contain or what not to do.

### Added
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

### Changed
- Plans created through the API without a specification still work; the checks apply to plans from the Main Agent.
- Version is now 2.21.0.0.

## V2.20.0.0 — PDF reading tools: QA can check PDF deliverables

### Added
- **`pdf_read_text`** — page count, the text of each page (up to 4,000 characters a page, 14,000 in all; pass `pages` for others) and how many images each page has, plus the title and author when set. A PDF without a text layer is reported as such.
- **`pdf_extract_tables`** — the ruled tables of a PDF as rows of cells (up to 10 tables, 30 rows each).
- Both are read-only and come with file reading, so QA, the Main Agent and every Specialist that can read files have them. They use pypdf and pdfplumber (part of the Data analysis libraries). The PDF group on the Tools page is no longer "planned", and the PDF Processing capability is available; turning the PDF group off removes the two tools.

### Fixed
- QA could not check a PDF deliverable: `workspace_read` only reads UTF-8 text, so the QA Agent wrote its own pypdf script, which failed, and judged the retail sales report "cannot verify" twice. QA's instructions now say to read PDFs with these tools and not to write scripts for that.
- `workspace_read` on a PDF now names the PDF tools instead of saying document parsing is not enabled.

### Changed
- Version is now 2.20.0.0.

## V2.19.2.4 — Tasks run in plan order; the final QA Task runs last

### Fixed
- **The final QA Task waits for every other Task.** A QA / acceptance Task (capability `quality_assurance`, or a name such as "QA: …", "Final check", "验收", "质检") now starts only when all other Tasks are completed, whatever dependencies the plan gave it. Planning, and start/resume of an existing project, also add the missing "QA waits for this Task" dependencies so the plan shows it. In the retail sales project the planner had given "QA: Deliverable Verification" priority critical and a dependency on Task 1 only, so it started right after Task 1 with four Tasks still to do.
- **Ready Tasks run in plan order.** Priority no longer lets a later Task overtake earlier ones; the planner writes Tasks in the order they should happen.
- A work Task whose name only looks like testing ("测试集划分", "Train-Test Split") is not treated as QA, and the rule never leaves nothing runnable: if a (bad) plan makes a work Task wait for the QA Task, the QA Task may still run.

### Changed
- Version is now 2.19.2.4.

## V2.19.2.3 — A failed script explains itself: failing line, the called function's real docs, repeated errors

### Fixed
- **A failed `python_run` now reports what a person would look up.** The script runs inside a small wrapper that, on an error, reads the live Python traceback and adds to the tool result:
  - `error_line` and `failing_code`: the script line where the error was raised;
  - `called_function`, `function_signature` and `function_doc`: the library function that line called, with its real signature and the start of its documentation, taken from the installed library with `inspect`;
  - `hint`, when it can be found by looking: an accessor that has the missing attribute (`Series.year` → use `.dt.year`), or the real column/key names closest to a missing key.

  Nothing is written for a particular library or error, so this works the same for pandas, matplotlib, sklearn or anything installed later. In the retail sales project the Data Analyst spent two attempts changing plotting code while the error was `pdf.savefig("monthly_revenue_trend.png")`; the result now names that line and shows `savefig(self, figure=None, ...)`: "The figure ... that is saved to the file."
- **The same error twice is called out.** When a run fails with the same error on the same line as the previous run, the result says `SAME ERROR AS THE PREVIOUS RUN: your last change did not fix it` and points at the failing line.
- **A rewrite sent as a patch is refused.** A `python_patch_run` edit of more than 40 lines is rejected with "that is a rewrite, not a fix"; the model had put the whole 6,800-character script into one edit.
- The saved error the next attempt receives includes the failing line and the called function's signature and documentation.

### Changed
- Version is now 2.19.2.3.

## V2.19.2.2 — The user's uploaded files reach the Specialist; requirements stay with the Task they belong to

### Fixed
- **Files attached in a Project's chat are now used.** Before each Task runs, the files attached in the Project's chats (csv, xlsx, json, txt, md, parquet, pdf, docx, pptx) are copied into the Project's artifacts folder, where python_run works and where system_facts measures their columns. Before, an uploaded file was registered and profiled but never put there, and on macOS python_run may read nothing outside the Project folder: the Data Analyst found no data, generated a 1000-row `retail_sales_data.csv` of its own and analysed that instead of the user's 1200-row `Test_Retail_Sales_1200.csv`.
- **No made-up data.** When a Project has input files, the Task instruction names them and says never to generate, simulate or invent data, and to stop and say what is missing instead. QA is told the same, and data the Specialist made up counts as a fail.
- **A requirement the planner put on several work Tasks stays only where it fits.** When one Task's text clearly matches it better, it is taken off the Tasks that match less than half as well. QA Tasks keep all requirements; a rule that matches no Task's text stays where it was planned. The planner had given "使用线性回归分析影响销售额的因素" to the EDA Task as well as to the regression Task.
- **"These items win" applies only to the Task's own part.** The note under the confirmed requirements now says they win for what this Task delivers, while work that belongs to another Task is still done there.

### Changed
- Version is now 2.19.2.2.

## V2.19.2.1 — Fix the saved script instead of rewriting it; stay in scope; PDF deliverables checked

### Fixed
- **A failed script is fixed, not rewritten.** Every `python_run` script of a Project Task is saved. When it fails, the result shows the lines around the error, and the new `python_patch_run` tool changes only those lines (exact old text → new text, at most 12 edits) and runs the script again. Before, a 4B model wrote the whole ~1000-token script again every round, 3-4 minutes each on an 8 GB M2, and each rewrite brought a new bug: the EDA Task of the retail sales project ran out of its 30-minute budget twice this way.
- **A retry starts from the last script.** The next attempt of a Task receives the saved script and its last error, and is told to patch it. The "time budget" and "tool-call limit" messages now say the same when a script is saved.
- **Specialists stay in their Task.** The Task instruction lists the other Tasks of the Project and their deliverables, and says not to do that work here. The EDA Task had been fitting regression models (the next Task's job) and failed on that code.
- **`.pdf`, `.ipynb`, `.py`, `.docx`, `.pptx`, `.png/.jpg`, `.svg`, `.html`, `.zip`, `.parquet` and `.sql` deliverables are checked.** Only xlsx/csv/json/txt/md were, so a Task whose deliverable was `eda_report.pdf` counted as successful without any file and went to QA, where QA judged a reply that only asked for libraries.

### Changed
- QA's check scripts are saved apart from the Specialist's, so a QA run never replaces the script the next attempt should fix.
- A saved Playbook records the final script of a patched attempt as one `python_run`, not the edits.
- Data Analyst and Excel Specialist prompts mention `python_patch_run`. If you edited them, the Prompts page shows "default updated".
- Version is now 2.19.2.1.

## V2.19.2.0 — Stop and Continue execution as one pair

### Added
- **Stop execution.** A running project can now be stopped from three places: the Execution page (the button under Runtime Monitor shows "⏹ Stop execution" while the project runs and "▶ Continue execution" after it stops), the "Stop execution" button on the newest "Execution resumed" notice in the project chat, or a short message in the project chat such as "停止", "暂停一下", "stop" or "pause execution". Longer sentences that only contain the word, such as "停止使用 pandas", are passed to the Main Agent as usual. The Main Agent also has a `stop_project_execution` tool.
- Stopping cancels the background worker and the running attempt, puts the interrupted task back to "not started" without using up one of its retries, marks the run as paused, and posts "⏹️ Execution stopped" with the interrupted task names and a "Continue execution" button. Finished tasks and deliverables are kept. Stopping asks for confirmation first.
- **A stopped project stays stopped after a backend restart.** Before, the only way to keep a project from auto-resuming at startup was to edit the database.
- "Continue execution" picks up the unfinished tasks. Only the newest notice in a project chat keeps a live Stop or Continue button.
- `POST /api/v1/projects/{project_id}/stop`.

### Changed
- On the Execution page, the main button at the bottom is now the single Start / Stop / Continue control; it no longer shows "Continue Project Execution" while the project is already running.
- Version is now 2.19.2.0.

## V2.19.1.0 — Task planning: up to 8 tasks, concrete merges, phases for large projects

### Changed
- **A plan may have up to 8 tasks** (was 6; `LOCAL_AGENT_MAX_PLAN_TASKS` still overrides). A final QA task stays part of the plan: it is the overall acceptance check against the confirmed requirements.
- **Over the limit, the Main Agent is told exactly what to merge**, for example "remove only 1: merge "Regression Model Code" into "Multiple Regression Analysis"", keeping every other task and the final QA task. Merges pick a step and the single step that follows it; QA tasks are never merged. Before, the message said only "merge to at most 6 tasks", and the 4B model merged a good 7-task regression plan into one task carrying all 7 files.
- **Far over the limit (more than 12 tasks), the Main Agent does not merge**: it proposes delivering the project in phases (at most 8 tasks each, each with its own deliverables) and plans phase 1 once the user agrees.
- **One task with more than 4 files is sent back** to be split by deliverable (1-2 files per task, ending with the QA task).
- **Invented capability names are mapped to real ones when the word is unambiguous**: regression, forecasting, statistics, feature, analysis → Data Analysis; report, documentation → File Management; QA, validation, review → Quality Assurance; pandas, python, script → Python Execution. A task keeps at most one guessed capability, and none when it already names a real one, so a guess cannot leave a task with no matching Specialist. Other names are still dropped and reported. Before, every name was dropped and the task was assigned by file type: the regression task went to the Excel Specialist because one deliverable was .xlsx.
- Task deliverables may be `.py`, `.ipynb`, `.pdf`, `.docx`, `.pptx`, `.png`, `.jpg`, `.svg`, `.html`, `.zip`, `.parquet` or `.sql` files, as well as `.xlsx/.csv/.json/.txt/.md`. Before, a task whose only file was `regression_model_code.py` was rejected as "no concrete file".
- The planning prompt asks for 1-2 files per task, real capability IDs, only the confirmed deliverables plus needed intermediate files, a final QA task, at most 8 tasks, and phases for larger work. If you edited this prompt, the Prompts page shows "default updated".

### Added
- **Deliverables that need a library that is not installed are flagged at planning time**: `.pdf` needs reportlab, `.docx` python-docx, `.png/.jpg/.svg` matplotlib. An install request is created (Install button under the Main Agent's reply and on the Tool page), or, with auto-install on, the Specialist installs it itself.
- `reportlab` (write PDF reports) joins the Documents bundle of the approved Python libraries and `requirements-analysis.txt`.
- Version is now 2.19.1.0.

## V2.19.0.0 — Python libraries: approved list, one-click installs, Agent requests

### Added
- **Tools → Built-in tools → Python → Libraries.** The approved list in two bundles — data analysis (pandas, numpy, scipy, statsmodels, scikit-learn, matplotlib) and documents (pypdf, pdfplumber, python-docx) — with the installed version of each package and an Install button per package and per bundle. Installs run `pip install` with the listed version range in the backend's own Python environment (the project `.venv`, the interpreter python_run uses), one at a time, up to 15 minutes, with the log shown live. New packages work in the next python_run without restarting the backend.
- **Your own packages.** A package name with an optional version range can be added to the list on the same tab, after a confirmation. URLs, paths, `git+` sources and pip options are refused.
- **Agents can request libraries** with the new `request_python_packages` tool: Specialists that have Python, and the Main Agent when a message asks to install something. Only listed packages can be requested. By default the request waits for you: an Install button appears in the chat reply and in the "Needs setup" list on the Tool page. With **"Let Agents install listed libraries without asking"** switched on, the system installs listed packages straight away. Nothing outside the list is ever installed by an Agent.
- **python_run knows what is installed.** Its description lists the installed libraries with versions and tells the model never to run pip. An `import` of a missing package now explains whether it can be requested or must be replaced. Before, the model tried `import pandas`, failed, and rewrote the script with the standard library.
- The Python row on the Tool page lists libraries that are not installed yet.
- `requirements-analysis.txt` installs the same set by hand: `.venv/bin/python -m pip install -r requirements-analysis.txt`. README and `docs/CONFIGURATION.md` describe both ways.

### Changed
- Version is now 2.19.0.0 in `VERSION`, `frontend/package.json` and `package-lock.json`.

## V2.18.0.0 — Tool framework: built-in tools, API tools, keys and Capabilities on one page

### Added
- **Tool page, rebuilt.** Five tabs — Built-in tools, API tools, Keys & connections, Capability, System tools. Lists stay short; viewing, editing and testing happen in modals (Overview, Settings, Access, Test). A "Needs setup" list at the top names every tool that cannot run yet and why.
- **Built-in tool groups** are described by manifests in `backend/tools/manifests/` and found at start-up: file reading, file writing, Excel, Python, database query, database changes, web search; PDF, OCR, images and archives are listed as planned. Their code cannot be changed on the page; how they are used can: enable or disable, provider, settings (web search: results per search), the description the model reads and the scene hints (each with Restore default).
- **Status is computed, never hand-written.** A group is Ready, Needs setup (missing key or dependency, named), Disabled or Planned. Only ready tools are offered to a model: a tool assigned to an Agent but not ready is listed as unavailable instead of failing mid-task.
- **Keys & connections.** Keys entered on the page are stored in `~/AgentWorkspace/.agent_state/secrets.json` (mode 600), outside the repository and never in Git. The page and the API show only the last four characters. A variable in `.env` with the same name still wins. Keys are replaced with `***` in error messages and logs. The SerpApi key has a Test button that reads the account's remaining searches without using one.
- **One `web_search` tool** for the Main Agent and for Specialists with the Web Search Capability (it was Main-Agent-only and hard-wired to `.env`). Provider: SerpApi; the key now goes in as the `api_key` query parameter. Results are short snippets plus the answer box (weather, exchange rates). The tool description carries the user's location from Settings, or asks the model to ask for it.
- **Requests about live information get web search automatically**: weather, news, exchange rates, prices, "today", "right now" and similar words (Chinese and English, editable as scene hints). "查一下今天的天气" used to get no tool at all. When web search is not set up, the Main Agent is told so and points the user to the Tool page instead of claiming it cannot search.
- **API tools**: authentication can be none, Bearer header, custom header (e.g. `X-API-KEY`) or query parameter (e.g. `api_key`), bound to a credential from Keys & connections; fixed parameters sent on every call; result fields that keep only the needed parts of the response; scene hints; a Test tab that works before the tool is enabled. The description must be at least 20 characters, because it is what the model reads. "Service on this computer" allows a `localhost` / `127.0.0.1` / `[::1]` endpoint you run yourself; other private addresses stay blocked.
- **Optional tools are capped at 8 per turn** (tools picked by scene hints, including web search); tools ranked by scene match come first. Tools a Task needs are never counted or removed.

### Changed
- **Capabilities page merged into the Tool page** (Capability tab, read only); the left navigation has one item fewer. Each Capability lists its tool groups and the Agents that have it, and its status comes from those groups.
- **Capabilities: 13 → 11.** Data Cleaning and Data Export granted exactly the same tool as Workspace File Management and are merged into it. Stored Agents, Task plans and planner output that still use the old IDs keep working: the IDs resolve to File Management, and "Data Cleaning" / "Data Export" are kept as descriptive skills for Specialist matching. The built-in Data Analyst now defaults to Data Analysis, File Management and Python Execution.
- Web Search is a real, assignable Capability (it was "planned"). Agent cards show "Needs setup" or "Disabled" with the reason when a Capability's tools are not ready.
- The System Core prompt (P1) now says Specialists have web search only with the Web Search Capability. If you edited P1, the Prompts page shows "default updated".
- `.env.example` no longer sets `OLLAMA_MODEL` (copying it used to switch the default model to qwen3:1.7b); every line is commented. README and `docs/CONFIGURATION.md` describe setting keys on the Tool page.
- Your existing API tools are kept unchanged. One whose description is under 20 characters shows "Needs setup" until the description is longer; one that looks like the built-in web search gets a note, and deleting it is up to you.
- Version is now 2.18.0.0 in `VERSION`, `frontend/package.json` and `package-lock.json`.

### Not yet covered
- PDF, OCR, web page reading, call history and monthly quotas (phase 2); image and archive tools, MCP (phase 3).
- The description the model reads can be edited for web search only; other built-in groups keep their built-in descriptions.

## V2.17.0.0 — Interface language, display language, formulas in chat, mixed-model execution and QA disagreements

### Added
- **Settings → Language.** One setting for the language of what the user reads in chats: system messages, card buttons, and model output (answers, project and task names, task descriptions, QA findings).
  - Choices: follow system (default), 简体中文, English. "Follow system" uses the language the browser reports on load (it follows the macOS language); before any browser has reported, the backend's locale (`LANG`/`LC_*` or macOS `AppleLanguages`) is used.
  - Stored in `~/AgentWorkspace/.agent_state/ui_settings.json`; API `GET/PATCH /api/ui-settings`.
  - A change applies to new content only. Stored messages, tasks and checklists are never rewritten. A confirmation card that is still waiting is re-rendered in the new language at the next edit.
  - File names, paths, code, quoted error messages, data values and requirement text quoted from the user are never translated.
- **Output-language layer in every model call** (`backend/core/language.py`). Prompts stay in English; each call gets a short "# Output Language" layer placed just before the current request: Main Agent, task planning, Specialist, QA, the minimal recovery profile and team planning. It is not editable on the Prompts page and adds about 120 tokens (by the app's own estimate).
- **Formulas in chat.** Messages render `$…$`, `$$…$$`, `\(…\)` and `\[…\]` with KaTeX (`frontend/src/markdownMath.jsx`). Prices such as "$5 and $10" or "$5-$10", and `$HOME` inside backticks, stay plain text. `*`, `_` and `|` inside a formula are no longer read as Markdown, and closing punctuation after an inline formula ("$c$。") no longer wraps onto its own line. Run `npm install` in `frontend/` once (adds `katex` 0.19.1).

### Changed
- System messages chose their language by guessing from the project name, the checklist or the last message, so one chat could mix languages. They now all follow the setting: completion/pause/failure notices, "execution started", Playbook messages, the requirement block appended to task descriptions, quick-project cards and buttons, the project-initiation and proposal cards, the "output limit" and "tool-call limit" replies, and the time-budget and internal-error pause reasons. The old guess is kept only as the last fallback, when no language is known at all.
- The "Discovery saved" and "tool-call limit" replies showed a literal `\n`; they now break lines.

### Added (QA disagreements)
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

### Changed (execution)
- Specialist and QA model calls are streamed. The 600-second HTTP timeout then applies between chunks, so a long Thinking round of qwen3:4b on an 8 GB M2 is no longer cut off as `ReadTimeout` before the "Thinking produced no output" fallback can run.
- A model that refuses Thinking (HTTP 400 "does not support thinking", e.g. qwen2.5-coder:3b) gets the request again without it. Later requests for that model omit it.
- Tool calls a model writes as text (a ```json block, `<tool_call>` tags, several bare objects, or one with a stray closing brace) are executed when they name a tool supplied in that request. A call whose JSON is broken gets one correction message, then fails with "Invalid tool-call JSON", which names the model and suggests one with native tool calling.
- "Continue execution" re-queues blocked Tasks whose failure was outside the Task, such as a model error. A Task stuck on its own content stays blocked unless the Task, its Specialist or the Agent's model changed. When nothing can run, one "没有可以继续执行的任务" message replaces the old "resumed" + "paused" pair.
- Only the newest notice keeps a live "Continue execution" button.
- A Project Chat reply that promises to retry or start but called no tool gets a system note and a "Continue execution" button.
- A Playbook no longer hands the Specialist last run's written documents (their numbers were copied verbatim). Only the file name and its headings are shown.

### Added (time zone, location, pages)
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

### Fixed
- Task Start/End (Execution table and task detail) were always "—": the page read `actual_started_at`/`started_at`, which do not exist. It now shows `actual_start`/`actual_completion`, or the planned dates. The task description keeps its line breaks.
- A checklist item that continues a "任务N（…）：…" block now stays with that block's Task, and a block header that names an Agent goes to that Agent's Task. Before, "不要写 Python" (said for the Excel task) was matched by word overlap to the Data Analyst task, whose own requirement is to use Python. This is fixed in both the Playbook path and the normal planning path.
- Version is now 2.17.0.0 in `VERSION`, `frontend/package.json` and `package-lock.json`. This release adds features (language, time zone, QA disagreements), so it raises the second number; the fourth number is for bug-fix releases only.

### Added (interface language)
- The frontend's own text now follows Settings → Language: page descriptions, hints, buttons, notices, confirmation dialogs and error messages (about 290 strings in the Chat, Projects, Workspace, Capabilities, Settings, Agents, Tools and Prompts pages). In English they were still Chinese before.
- A language change applies at once, without a reload. "Follow system" uses the browser language until the backend answers.
- Removed two fixed decorations: "Ollama local" at the top right (always green; nothing checked Ollama) and the "本机用户 / 聊天记录保存在本地" row at the bottom of the chat sidebar (its "···" did nothing).
- Stored values are not translated: the "未分类" category and existing category names stay as they are, and `/搜索` still works next to `/search`.

### Not yet covered (step 3)
- In Chinese, headings and labels that were written in English (for example "Projects", "Workspace", "Refresh") stay in English.
- Backend error messages (about 300), including errors handed to Specialists such as "缺少交付物".
- The Main Agent recovery instruction ("[系统] 检查当前项目执行问题…") is model-facing and stays as it is; the model answers in the selected language.

## V2.16.0.3 — Prompt Management, python_run sandbox, slimmer Main Agent prompt

### Added
- **Prompt Management page** (new "Prompts" item in the left navigation). It manages every prompt above the project level; project prompts stay on each project page.
  - **Levels.**
    - System: safety P0, system core P1, global rules P3, Main Agent role.
    - Role: every Specialist, including custom Agents.
    - Process: planning role and rules, replan rules, project proposal (confirmation card), recovery guide, Specialist and QA execution rules, the QA review instruction, and Main Agent evidence/routing/capability rules.
  - **Storage.** Defaults are files under `backend/prompts/` (in Git). Every save is an immutable version in the database (`sys_prompt_versions`), and a pointer selects the version in use. Rollback and "restore default" only move that pointer, so no version is ever lost.
  - **Protection.** Prompts the workflow depends on keep protected tool names, JSON keys and `$placeholders`; a version that drops one cannot be saved or activated.
  - **Release updates.** When a release changes the default of a prompt you customised, the page flags it and shows the difference.
  - **Compare and preview.** Diff against the default, an older version or the previous release's default. Preview the assembled prompt for each kind of model call, optionally with a project.
  - **Check all.** Validates structure and measures each assembled prompt against the context window. It does not judge wording: whether a change improves behaviour shows only in a real project run, and the page says so.
  - **Export / import.** Export your versions to JSON and import them on another machine; unknown prompt ids are reported, not guessed.
  - **Agent Management.** Saving a built-in Agent used to copy its whole role prompt into `specialist_agents.json`, freezing it: later default updates never arrived. On startup:
    - modified copies become a "migrated" version on the Prompts page;
    - identical copies are dropped.

    Role edits in Agent Management are now saved as versions.
- **Playbook tab.** Lists saved Playbooks with use and success counts, the requirement checklist, each task's Specialist and dependencies, and the recorded tool calls (including the python_run script). Playbooks can be deleted.
- **Model settings tab.** Shows the effective Thinking setting per step, the seed, the Thinking output cap, the sampling mode and the environment variable that changes each one.
- **Inline checklist editor.** The confirmation card has an "编辑需求清单 / Edit checklist" button: edit, delete or add items in place. Saving sends the whole list as one chat message, which replaces the pending checklist.
- **python_run is confined to the folders agents may already use** (`backend/tools/python_sandbox.py`).
  - **Write:** this project's folder, a private temp folder, and the Project Permissions folder when its write switch is on.
  - **Read:** additionally the AgentWorkspace, the Project Permissions folder (when read is on), the Python installation, and anything outside the home folder.
  - **Never:** `.agent_state`, hidden files or dependency folders in the project folder, the rest of the home folder, or starting other programs.
  - **How it is enforced.** An audit hook turns a forbidden access into a PermissionError with an actionable message, on all platforms. On macOS the same rules also run under `sandbox-exec`; that layer is probed once per process and skipped with a warning if the probe fails, so python_run never breaks because of it.
  - **Environment.** The script gets no backend environment secrets, and its HOME, TMPDIR and caches point at the temp folder.
  - **Off switch.** `LOCAL_AGENT_PYTHON_SANDBOX=off` restores the old behaviour.
- **Database export totals.** `export_tables_to_excel` returns `rows_written_total`, `rows_total_all`, `tables_with_rows` and `empty_tables`, and tells the Specialist to copy these instead of adding numbers up. `list_exportable_tables` returns totals as well.
- **Index sheet.** When a table name had to be cut to Excel's 31-character sheet limit, the workbook gets an `_index` sheet mapping each sheet to its full table name and row counts. `index_sheet` is `auto`, `true` or `false`; workbooks without shortened names are unchanged.
- **Capability check while planning.** Task capabilities are checked against the live capability list.
  - Known synonyms are corrected (e.g. `excel` → `excel_processing`).
  - Unknown names are removed and reported to the Main Agent with the list of valid IDs. They are never guessed.
  - `update_project_task` refuses a capability list that contains only unknown names.

### Changed
- **Main Agent prompt de-duplicated** (item 14 of the deferred list: compaction timeouts on long chats). Every rule is kept; repeated ones were merged.
  - The same "only supplied tools / no invented results / success needs a tool result" rules appeared in P0, four role sections, the evidence contract and the routing block.
  - The role, evidence, routing and capability texts went from about 16,800 to 9,200 characters. The fixed part of a normal Main Agent turn went from about 19,300 to 11,700 characters (about 3,900 tokens).
  - Planning, Specialist and QA prompts are byte-for-byte unchanged, so the project execution path that now runs end to end is not affected.
  - The previous texts ship as "V2.16.0.1 旧版默认" and can be switched back to with one click.
- A complete new project request sent while a confirmation card is pending now replaces the card. Before, it was appended to the old checklist as one long requirement.

### Database
- Migration v026 adds `sys_prompt_versions` and `sys_prompt_state`. It only adds tables, so existing data is unchanged.

### Known limits
- The macOS `sandbox-exec` layer could not be run in the development environment. It is probed on your Mac at the first python_run; the log line `[PYTHON_SANDBOX]` says whether it is active. The audit-hook layer applies either way.
- The audit hook stops ordinary Python file and process calls. A script that deliberately bypasses Python (e.g. through ctypes) is only stopped by the macOS layer.

## V2.16.0.2 — Stabilisation: confirmed requirements, Playbooks and per-step model settings

The V2.16.0.1 test runs kept failing in new places, and each fix was a patch for the last failure. This version removes the main causes instead:

- the planning model summarised the request and dropped details;
- a goal that had succeeded once was re-planned and re-scripted from scratch on every later run;
- model calls set no sampling options and no seed, so every run produced different results;
- there was no total time limit for a run;
- the system did not check files itself.

### Added
- **Confirmed requirement checklist.** The project card shows the request as a numbered checklist (R1..Rn). Before confirming, the user can edit it: add an item by saying it, remove one with "删除 R3" / "remove R3", or change one with "R2 改为 …" / "change R2 to …". The Main Agent's `propose_project` tool fills the checklist and copies numbers, formats and limits exactly; requests that skip the model are split into one item per sentence or numbered point. The checklist is stored per project (`sys_project_requirements`).
- **Requirement coverage, enforced by the system.** Each task in `create_project_task_plan` lists the requirement codes it delivers. After the plan is saved:
  - The system gives each requirement no task claims to the best-matching task.
  - The system appends the confirmed text of each task's requirements, word for word, to the task description. If the Main Agent later rewrites the description, the system appends the text again.
  - If a task names a file that another task delivers, the system makes it wait for that task. This fixes the README task that started before the report existed.
- **Per-requirement QA.** QA receives the task's requirements and must return a pass/fail result for each one. A "pass" verdict that marks any requirement as failed counts as a fail, and each finding names its requirement code.
- **System checks on deliverables.** These run before QA and need no model:
  - Hard defects fail the attempt immediately with a precise retry message: an empty file, an unreadable workbook, a blank sheet, a CSV without data rows, rows with the wrong number of cells, or invalid JSON.
  - The measured facts go to QA, so QA does not spend its few rounds measuring them again: row counts, columns, duplicate rows, sheet names and bold headers.
- **Playbooks.** A project whose tasks all passed gets a "保存为 Playbook" / "Save as Playbook" button; typing "保存为 Playbook" in the project chat also works. A Playbook stores:
  - the checklist and the task structure (tasks, Specialists, dependencies, which requirements each task owned);
  - the tool calls that made each task pass, including the python_run script.

  A new request that matches a Playbook shows it on the card. On confirmation, the system builds the plan from the Playbook with no planning model call, maps the new checklist onto its tasks, and starts execution. Each Specialist receives the method that worked last time as a starting point. Reply "不用 Playbook" / "no playbook" to plan from scratch. API: `GET /api/v1/playbooks`, `POST /api/v1/projects/{id}/playbook`, `DELETE /api/v1/playbooks/{id}`.
- **Per-step model settings** (`backend/core/generation_profiles.py`).
  - Thinking is on for planning, recovery turns, the first Specialist round (where the main script is written), the round after a failed tool call, and the QA verdict. It is off for routine rounds and QA inspection.
  - Qwen3-family models use the sampling settings from the model card:
    - with Thinking: temperature 0.6, top_p 0.95, top_k 20, presence_penalty 0;
    - without Thinking: 0.7, 0.8, 20, 1.5.
  - All calls use a fixed seed (42).
  - A Thinking call is capped at 6,144 output tokens; if it returns nothing, the round is retried once without Thinking.
  - Overrides: `LOCAL_AGENT_THINK_<STEP>=on|off` (e.g. `LOCAL_AGENT_THINK_SPECIALIST=off`), `LOCAL_AGENT_SEED` (a number or `off`), `LOCAL_AGENT_THINK_NUM_PREDICT`, and `LOCAL_AGENT_SAMPLING=off`. `LOCAL_AGENT_MAIN_THINK_MODE=off` still disables Main Agent Thinking everywhere.
  - num_ctx is deliberately not varied per step: on Ollama a different num_ctx reloads the model, which costs more than it saves on an 8 GB machine.
- **Total time cap per execution run** (default 3 hours, `LOCAL_AGENT_PROJECT_TIME_BUDGET_SECONDS`). When the cap is reached, execution pauses with a notice and a "继续执行" button. Finished work is kept, and no Main Agent recovery turn is started.
- **End-to-end tests with a scripted model** (`backend/tests/test_e2e_project_flow.py`). Everything except the model is real, from the chat card to the completion notice. Six scenarios:
  1. A four-task project where the plan forgets one requirement and one dependency. It runs to completion, is saved as a Playbook, and the same goal then runs again from the Playbook without a planning call.
  2. A workbook with a blank sheet is rejected and redone, and a QA "pass" that fails a requirement leads to rework.
  3. Thinking that exhausts its budget is retried without Thinking.
  4. The time cap pauses the run, and resuming finishes it.
  5. A restart in the middle of a task.
  6. A stuck task goes to the Main Agent with the checklist. The Main Agent rewrites the task, the requirement text survives the rewrite, and the project finishes.

### Changed
- The default Specialist time budget is 30 minutes (was 20), to leave room for Thinking on the first round (`LOCAL_AGENT_SPECIALIST_TASK_BUDGET_SECONDS`).
- The Main Agent's recovery turn lists the confirmed checklist and which task owns each item.

### Fixed
- "Latest attempt" queries used timestamps with one-second resolution. When two attempts finished within the same second, the system could pick the interrupted attempt, and the task stayed in "under review". The insertion order now breaks the tie.

- All tasks of a plan are created within the same second, and their order then fell back to the random task ID. As a result, the Tasks page showed them shuffled, and the worker could start any ready task, not the first one in the plan. Tasks now keep their plan order (insertion order breaks the tie) everywhere: the task list, dispatch, notices, recovery turns and Playbooks.
- Starting or resuming a project now adds missing "wait for the task that produces this file" dependencies. This also covers projects planned before this version, where a README task without dependencies ran before the files it describes existed.

- The "保存为 Playbook" button did nothing on the project page. That page called a notice function it does not have, so the click failed before any request was sent. Saving now confirms in the chat itself: a "✅ 已保存 Playbook…" message appears, and the button is removed, so every page shows the result after its refresh. Clicking again (or typing "保存为 Playbook") reports the existing Playbook instead of creating a duplicate. The same missing function also broke the confirmation after uploading attachments and after team formation on the project page; the project page now has its own notice line.

### Database
- Migration v025 adds `sys_project_requirements`, `sys_task_requirements`, `sys_playbooks` and `sys_project_playbook_links`. It only adds tables, so existing data is unchanged.

### Known limits
- Playbook matching uses word overlap, not meaning; a reworded request may not be matched. Different requests may also match: check the Playbook name on the card.
- A Playbook replays the task structure and methods. If the new checklist has an item the Playbook never had, that item goes to the most similar task, and the Specialist has to adapt the method.
- Thinking on the first Specialist round adds roughly 2–7 minutes per task on an M2 at ~15 tokens/s. Turn it off with `LOCAL_AGENT_THINK_SPECIALIST=off` if that costs more than it gains.

## V2.16.0.1 — Main Agent Self-Recovery & Database Export Fixes

Found by a test project that exports this system's SQLite tables to Excel.

### Fixed
- Ordinary text containing "with" (e.g. "export all tables with full structure") was executed as SQL in the database pre-check, which failed with "Database Inspection Failed". Only explicit SQL (an "execute the following SQL" marker, a code block, or a message that starts with SQL) is executed now. The failure message also no longer shows literal `\n`.
- Tasks that declared `database:read` could not be assigned: `list_available_agents` showed legacy permission labels, while assignment uses registry capability IDs. The Main Agent now sees the registry capability IDs, and legacy database labels map to `data_analysis`.
- Tasks with no declared capability went to the alphabetically first Specialist (Data Analyst). Tasks delivering `.xlsx` now prefer the Excel Specialist, and QA is never picked for producing work.
- When execution paused because no Specialist could take a task, nothing was posted in the Project Chat. A pause notice now names the tasks and the resume button.
- File names on the project confirmation card are shown in code format, so underscores are no longer rendered as italics.

### Added
- Main Agent self-recovery: when background execution stops on a problem the Main Agent can fix (a task no Specialist can take, blocked tasks, a dispatch error), the backend starts one Main Agent turn in the Project Chat. That turn includes the error, the unfinished tasks with their IDs and capabilities, and the available Specialists. The Main Agent can repair the task (`update_project_task` now accepts description, completion criteria, deliverables and required capabilities), reassign it, and resume. A project gets at most 2 recovery turns in total until the user writes again (see the fifth test run below); then the Main Agent explains what the user needs to do. In the Chat these turns appear as a collapsible system note.
- A failed database pre-check is now passed to the Main Agent as context ("retry with the database tools yourself, or ignore it if the task does not need the database") instead of replacing its reply. The canned failure text is used only when the Main Agent produced no reply.

### Fixed (local model contention, found in the second test run)
- A Specialist call could wait in the local model's queue behind the Main Agent's reply and time out after 180 s (`ReadTimeout`). Then the Main Agent's end-of-turn model unload removed the model the Specialist was using. Now:
  - The turn ends with a factual reply (tasks, assigned Specialists, "I will post here") as soon as `start_or_resume_project_execution` succeeds, without another model call.
  - The model is not unloaded while a Project worker is running.
  - The Specialist timeout defaults to 600 s (`LOCAL_AGENT_SPECIALIST_TIMEOUT_SECONDS`).
- A Task that failed twice stayed `rework_required` and was never retried or marked blocked, so execution paused with "no dependency-ready task". It is now retried until the third failure marks it blocked. The pause notice names the blocked Task and its last error, and the Main Agent recovery turn is started.
- The Main Agent explained a stuck Task from old chat text. `get_project_orchestration_context` and the recovery turn now include each unfinished Task's `last_error`. When the Main Agent re-queues a Task (`status=not_started`), its retry count is reset.
- Chat rendering: underscores inside words (`not_started`) are no longer treated as italics, and Markdown tables render as tables.

### Fixed (third test run: "重新开始第一步" ran for 70 minutes)
- In a Project-bound Chat, a message without the words "项目/任务" (e.g. "重新开始第一步") did not get the Task/Project control tools, so `start_or_resume_project_execution` was "not registered". The Main Agent then ran the SQL Agent synchronously with `delegate_to_specialist`, which blocked the Chat turn for 70 minutes (a timeout, then the 12-round limit). Project-bound Chats now always offer the control tools and no longer offer synchronous delegation; Specialist work runs as Tasks in the background worker.
- A single `sqlite_master` query returned ~48k characters, and every later Specialist round took 3–7 minutes. Specialist tool results are now capped at 8,000 characters (`LOCAL_AGENT_SPECIALIST_TOOL_RESULT_MAX_CHARS`) with a note to narrow the query.
- When conversation compaction timed out, the fallback dropped older messages, including the user's requirement change ("only the data, not the schema"). Earlier user messages are now kept verbatim (short form) in that fallback.

### Fixed (fourth test run: plan and start claimed in prose only)
- After the project card was confirmed, the Main Agent printed the `create_project_task_plan` and `start_or_resume_project_execution` arguments as JSON text and wrote "任务计划已创建 / 项目执行已启动". No tool had been called: there were no Tasks, no Team and no execution. Now:
  - A bare JSON object that exactly fits one supplied tool's parameters (all required keys present, no unknown keys) is executed as that tool call.
  - On the project-start turn, if the project still has no Tasks or has not started, the backend creates one Task from the confirmed card (with `database_query` when the goal mentions a database) and starts execution. The reply says that this happened.
- The project-start turn no longer runs the database pre-check. It had injected 16 table schemas and forced "minimal context recovery", which dropped 30 history messages.

### Added
- `export_tables_to_excel` and `list_exportable_tables` for Tasks that declare `database_query`. They export whole application tables to one `.xlsx` in one call: one sheet per table, header = columns in table order, read-only connection, table names validated against `sqlite_master`. An "export tables to Excel" project is now one Task and one tool call instead of many SQL rounds.

### Changed
- A Project Task that declares a database capability (e.g. `database_query`) gets read-only `sqlite_query` access to the application database. Other Project Tasks still have no database tools.
- Main Agent prompt: when the user changes requirements of a running Project, update the affected Tasks before resuming.
- `propose_project` now asks for the objective in the user's language and keeps the user's exact scope, without adding work the user did not ask for.

### Fixed (fifth test run: first 4-task / multi-Specialist project failed after 82 minutes)
- After the Main Agent re-queued a blocked Task, every dispatch failed with `UNIQUE constraint failed: sys_task_executions.task_id, attempt_number`. Resetting the retry count restarted the attempt number at 1, and the schema only allowed attempts 1–3 per Task. Now:
  - The stored attempt number continues from the highest recorded one; the 3-attempt limit applies per retry window (`retry_count`), which the Main Agent resets after fixing a Task.
  - Schema migration v024 rebuilds `sys_task_executions` without the 1–3 cap. Existing executions, results and QA reviews are kept; the rebuild runs with foreign-key actions switched off so linked rows are not cascaded.
- `create_project_task_plan` failed with `unhashable type: 'list'` when a task depended on two tasks (`"depends_on": ["TASK-02","TASK-03"]`). On retry the Main Agent dropped that dependency and replaced every capability with `python_execution`. List-shaped and comma-separated `depends_on`, and `depends_on` on the task itself, are now expanded into one edge per prerequisite.
- All Specialists have `python_execution`, so tasks declaring only that went to Data Analyst (first by ID); the File Manager and Developer the user named were never used. Now:
  - `create_project_task_plan` accepts `assigned_agent` per task, and the Main Agent is told to set it when the user named the Specialist.
  - Automatic assignment ignores generic capabilities when ranking, prefers a Specialist named in the task text, and never gives producing work to the QA Agent.
- A rework attempt wrote `artifacts/sales_clean.csv`, which landed in `artifacts/artifacts/` because `python_run` already runs inside `artifacts/`. The attempt was then failed for missing deliverables. `python_run` now moves such files up into `artifacts/` and says so. It also notes when a script wrote no file.
- Specialist calls grew from 10k to 48k characters because every round resent every earlier script and output; single calls reached 5–10 minutes until one timed out. The model now gets only the last 2 tool rounds in full; older rounds are shortened (the stored transcript is unchanged). One Specialist attempt also stops after a 20-minute budget (`LOCAL_AGENT_SPECIALIST_TASK_BUDGET_SECONDS`) with advice for the next attempt.
- Recovery turns:
  - They no longer run the database pre-check, which table names in the error text had triggered (about 14k extra tokens per turn).
  - Program or database faults in the worker are reported as system errors and are no longer handed to the Main Agent, which cannot fix them by changing Tasks. Rule refusals (for example, the retry limit) are still handed over.
  - All problem kinds share one budget of 2 turns per project until the user writes again. Before, "blocked" and "failed" each had their own budget, so this run used 3 turns.
- The "execution started" reply shows task status in Chinese and which tasks each task waits for.

### Fixed (sixth test run: the resumed Task still could not be done right)
After the fifth-run fixes the project resumed without errors, but the same Task failed again (12-round limit, then a QA rejection). The causes were in the system, not only in the model:
- `python_run` and the workspace file tools disagreed about paths. The file tools read `artifacts/sales_clean.csv` as the file in the artifacts folder; inside `python_run`, which already runs in that folder, the same path raised `FileNotFoundError`. Creating an `artifacts` folder was refused with a confusing "workspace root" error. 7 of 12 rounds in one attempt were lost to this. During a `python_run` script, `artifacts/<name>` now means the same file as `<name>` (a temporary link, removed when the script ends). The refusal now says the folder already exists and to use file names.
- A retry was told about the newest failed QA review even when it belonged to a much older attempt. Attempts 4 and 5 kept chasing "196 records" from attempt 1 and inspected leftover files from earlier attempts. Retries now get only the outcome of the latest earlier attempt (its error, or the QA verdict on its result), plus a note that existing files may come from failed attempts and must be regenerated.
- When QA rejected a Task again after its retries, execution only paused for the user. That stop is now handed to the Main Agent with the QA findings and the Specialist's own report. The Main Agent is asked whether the task or criteria are ambiguous or do not add up (this run: "generate 200 rows, add 5 duplicates and 5 blanks, 190 after cleaning"), to rewrite them step by step with exact counts, and to resume. It shares the 2-turn recovery budget.
- Specialist rule: counts in the final report (rows, records, amounts) must be copied from tool output; a mismatch with the completion criteria must be reported, not covered by copying the criteria. In this run the script printed 200 and the report claimed 190.

### Fixed (seventh test run: QA of the Excel report "hung" for 7 hours)
With the task text clarified, task 1 passed QA and the Excel report was produced. QA of the report then used all 12 rounds without a verdict, although it had already found a real defect (header row not bold). The project paused at 00:29 and waited 7 hours; the task still showed "QA in progress", and the notice read "QA did not pass" with a reason about a "Specialist".
- When QA runs out of rounds (now 8, `LOCAL_AGENT_QA_MAX_TOOL_ROUNDS`) or time (10 minutes, `LOCAL_AGENT_QA_TIME_BUDGET_SECONDS`), it is asked once, without tools, for a verdict from the evidence it already gathered. A defect it saw becomes a `fail` with findings, so the Specialist reworks it.
- A QA run that still gives no verdict is retried once automatically. A second one pauses the run with its own notice, "QA could not finish its check", which says the deliverable is not known to be wrong. The task's QA status becomes `pending` instead of staying `in_progress`, and "Continue" re-runs QA.
- The "QA did not pass" notice now lists QA's findings.
- A short notice is posted when a task is done and QA starts, so the wait is visible in the chat.
- `workspaces/<project_id>/artifacts/<name>` now works inside `python_run` (temporary link, removed after the script), like `artifacts/<name>`.
- The QA instruction asks for structure inspection instead of reading whole files, and for one checking script that prints a PASS/FAIL line per criterion.

### Fixed (eighth test run: the Excel task failed 6 times in a row)
QA found real defects in the report (a blank default `Sheet`, headers not bold) and the Excel Specialist reworked it, but every rework ran out of its 12 rounds. The model misused openpyxl (`wb.sheet_names`, `wb.remove('Sheet')`), copied a shortened project id into paths, and sent `excel_create_workbook` its 190 rows as a JSON string, which was refused. The system then re-queued the same Task text six times; the Main Agent's second repair even removed its own fix.
- New tool `excel_report_from_csv`: one call builds a detail sheet plus grouped summaries (by a column, or by month of a date column) from a CSV in `artifacts/`. Headers are bold, money columns use `0.00`, there is no blank default sheet, and months are read from `2026-06-04`, `2026/6/4`, `2026 年 6 月 04 日` or `20260604`. It returns the sheet names, group rows and column totals for the report. Specialists are told to prefer dedicated tools over hand-written Python.
- `excel_create_workbook` accepts `sheets`, `headers` and `rows` sent as JSON strings.
- `excel_inspect_workbook` now reports sheet names, blank sheets, data row counts, whether each header row is bold and the number formats of the first data row, so QA can verify formatting without writing code.
- Stuck Tasks:
  - A run-out-of-rounds, run-out-of-time or missing-deliverable failure is retried once with feedback; the second one blocks the Task and goes to the Main Agent, instead of up to three identical retries per window.
  - The recovery turn lists stuck Tasks with the Specialist's last tool errors, and says that a plain status reset will be refused.
  - `update_project_task` refuses `status=not_started` for a stuck Task unless the description, completion criteria, deliverables or capabilities change, or the Task was reassigned after the failure. The error says what to change.
  - Round and time limits are no longer described to the Main Agent as temporary problems.
- File tools treat any `workspaces/<id>/artifacts/...` prefix as the project's own artifacts folder, so a mistyped or shortened project id still finds the file. `python_run` explains a wrong project id in a failing path.

### Fixed (ninth test run: delivered, with an overwritten log and a silent pause)
The project finished: the Excel report built with `excel_report_from_csv` was exactly right. Two system problems remained:
- `cleaning_log.md`, a deliverable of the first Task, had been overwritten during an Excel Task rework, and later QA did not notice. While a Task runs, the deliverables of other Tasks that are completed or awaiting QA are now snapshotted. After every tool call, a changed or deleted one is restored, and the tool result tells the Specialist that those files are read-only for it. A Task can still rewrite its own deliverables.
- After a backend restart the persisted worker resumed the same execution run, and its "blocked" pause notice was dropped as a duplicate of the one posted hours earlier. The project looked finished while a Task was still blocked. Pause notices (blocked, QA did not pass, failed) are now de-duplicated per worker session instead of per run.

### Validation
- Backend regression suite: 541 passed, 8 subtests passed (22 new regression tests in `test_database_export_project_fixes.py`, 16 in `test_multi_task_recovery_fixes.py`, 9 in `test_agent_execution_fixes.py`, 10 in `test_qa_flow_fixes.py`, 14 in `test_excel_report_and_stuck_tasks.py`, 4 in `test_deliverable_guard_and_notices.py`).
- Migration v024 tested on a copy of a real V2.16.0.1 database: row counts of executions, results and QA reviews unchanged, QA review links kept, integrity and foreign-key checks clean.
- Frontend syntax check (esbuild): passed.

### Known issues (deferred)

- `export_tables_to_excel` reports per-table counts only, so the Specialist computes totals itself and can get them wrong (test run: summary said 25 rows / 8 tables, actual 42 / 9). Planned: return `rows_total_all` and `tables_with_rows` in the tool result.
- Sheet names are cut to Excel's 31-character limit (e.g. `sys_project_orchestration_conte`). Planned: add an index sheet mapping sheet name → full table name → row count.
- Main Agent sometimes writes task capabilities without checking `list_available_agents` (e.g. `sqlite3`); self-recovery fixes it but costs a few minutes.
- History compaction still times out on long project chats because the Main Agent prompt and tool schemas are large; needs a dedicated prompt/tool slimming release.
- `python_run` is not restricted to the project workspace.

## V2.16.0.0 — Conversational Project Delivery Loop & UI Polish

### Added
- Quick Project creation from Chat: the Main Agent calls a `propose_project` tool, the user confirms on a card, and the backend creates the Project, activates the initial P4 baseline automatically and starts execution.
- Project outcome notices in the Project Chat: completed / waiting-review / blocked / failed messages list deliverables (file names and sizes), Task results, a result summary and the project folder path.
- Notice actions: "Open deliverables folder" and "Open project Workspace" buttons (`POST /api/v1/projects/{id}/open-folder`), and a "Resume" button on pause notices (`POST /api/v1/projects/{id}/resume-from-chat`) that posts a "resumed" notice.
- Live execution state: `project_execution_state()` is injected into every Main Agent turn as LIVE PROJECT EXECUTION STATE, and `get_project_orchestration_context` returns an `execution_state` block, so the Main Agent no longer guesses whether a Project is running.
- `GET /api/chats/{id}/revision`; the frontend polls it every 8 s so notices posted by the background worker appear without a manual refresh.
- Version number shown at the bottom of the left sidebar (from `/api/status`).

### Changed
- Intent handling is bilingual (Chinese/English) and relies on model intent plus tool calls instead of hard-coded phrases.
- Left navigation order: Chat & Inquiry first, then Projects; the app opens on Chat.
- The Chat page reopens the last-used conversation (remembered locally; falls back to the most recently active chat).
- The default category for new chats is `Chat` instead of `工作`. Existing `工作` chats are migrated to `Chat` once at startup; `Chat` is protected from deletion.
- Empty custom chat categories are hidden in the sidebar (Project and Chat are always shown).
- Project Team tab shows only Assigned Specialists; the Available Specialists table was removed (manage all Specialists on the Agents page).
- Projects list "Team" count and the Overview resource card now include Specialists assigned through Tasks.
- Completed Projects show "Completed" consistently in the header and badges, with a "delivered" lifecycle badge; the P4 warning is no longer shown on completed or cancelled Projects.
- Removed the leftover prototype note from the Workspace page.

### Fixed
- QA: lenient parsing of QA decisions (code fences, slightly malformed JSON), retry of pending QA in the worker, a single nudge when the model returns an empty reply, and path aliases so `artifacts/...` and `workspaces/<pid>/artifacts/...` resolve correctly.
- Deliverable enforcement, `python_run` support and Task Plan validation for Specialist tasks.
- P4 auto-activation when execution starts.
- Outcome notices go to the most recently used Project Chat.

### Validation
- Backend regression suite: 467 passed, 8 subtests passed.
- Frontend production build (Vite): passed.
- End-to-end on macOS with Ollama: Project "销售报表分析" completed and delivered `sales_report.xlsx` into Chat.

## V2.15.0.2 — Execution Worker Truthfulness & Project Team Runtime Visibility

### Fixed
- An existing `active` Execution Run is no longer treated as proof that a live worker exists. A stale active run with no in-process worker is retired with an audit event before a fresh run is created; historical Run and Task evidence is preserved.
- The persistent worker now records worker liveness in `metadata_json` and updates a heartbeat while it is running.
- A worker that cannot find a dependency-ready, assigned task now pauses the Execution Run and Project instead of leaving the Project falsely marked as Executing.
- Task-level QA is dispatched to a separate QA Agent Job with read-only inspection tools. The QA decision, findings, evidence and QA Job status are persisted; a valid pass lets the worker continue, a fail triggers bounded rework, and missing/invalid QA evidence pauses the Run.
- A waiting-review workflow can resume after all QA gates have been resolved; it no longer remains permanently stuck in `waiting_review`.
- Missing Task Plans, blocked tasks, worker exceptions and worker iteration-limit exits now persist explicit paused/failed states and reasons.
- Project-bound Chats always receive bounded read-only Project management tools, including short status follow-ups, reducing Main Agent `ToolNotFound` errors. Mutation tools remain separately gated.
- Project Team now displays enabled runtime Specialists and their real capabilities/tools independently from persisted Task Assignments. Cancelled historical Tasks are excluded from the active assignment roster.
- Legacy Task Plan capability labels (for example `data_generation`, `excel_creation`, `excel_write`, `data_validation`) are normalised to canonical registered capabilities during assignment. Unknown capabilities and unavailable tools remain explicit gaps; they are not silently granted.
- Specialist tool-call rounds are configurable (default 12, bounded 4–24) to support multi-step file workflows without unbounded loops.
- Built-in Specialists inherit the configured `OLLAMA_MODEL` instead of silently loading a hard-coded 4B model for Excel/QA. Explicit per-Agent model selections remain respected; this reduces unexpected extra model loads and Metal memory pressure on Macs.
- Successful Specialist Tasks now invoke a separate QA Agent Job with read-only inspection tools. Structured QA decisions and evidence are persisted; only a valid QA `pass` completes a QA-required Task. QA failure schedules bounded rework; missing evidence, malformed QA output or model errors pause the Run for resolution. A QA Agent task is not sent back to the same QA role for self-review.

### Validation
- Added regression tests for stale Run recovery, no-assignment worker pause, Project on-hold state, bound-Project read-tool availability, Team runtime roster visibility and Specialist tool-round bounds.
- Backend regression suite: 391 passed, 8 subtests passed.
- Python compile checks: passed.
- Isolated FastAPI startup and OpenAPI route registration: passed (122 routes).
- Deterministic local tool-chain acceptance: passed (20-row CSV, XLSX workbook, independent read-only workbook inspection and category-total verification).
- Frontend production build could not be rerun because Vite dependencies are not present in this isolated environment and the npm cache has no offline copy. Existing `frontend/dist` is retained; the updated JSX source still requires a local production build check.
- Real macOS Ollama/Metal execution remains environment-dependent and must be verified on the user's Mac before claiming production E2E success.

## V2.15.0.0 — Main Agent Context & Project Execution Reliability

### Fixed
- Bound-Project intent routing now recognises concise execution commands including “启动项目 Execution”, “执行本项目” and equivalent English forms before broad new-project Discovery patterns.
- Project-wide execution requests are classified as existing-project operations so the management mutation toolset, including `start_or_resume_project_execution`, is exposed for the bound Project.
- Read-only SQLite tools are no longer exposed by default on ordinary Project/Chat turns. They are registered only when the current request is explicitly a database query, preventing SQL fallback from becoming an accidental substitute for missing Project APIs.
- Tool results are compacted only when re-entering model context. Full original tool results remain persisted in the Chat transcript; large schema/query responses no longer get replayed verbatim into every subsequent inference.
- Historical tool messages are compacted before context assembly, and the model request boundary performs a final compaction pass with a context-window safety check. Requests that still exceed the configured window are rejected before sending to Ollama rather than issuing an over-context inference request.

### Added
- Added a reusable, loss-aware tool-result compactor with metadata preservation, bounded arrays/strings and explicit truncation metadata.
- Added regression coverage for bound-project execution routing and tool-result compaction.

### Validation
- Backend: 376 passed, 8 subtests passed.
- Python compile checks: passed.
- Isolated FastAPI startup and OpenAPI route registration: passed (122 routes).
- Deterministic local tool-chain acceptance: passed (20-row CSV, XLSX workbook, independent read-only workbook inspection and category-total verification).
- Frontend production build: not rerun; the uploaded source package's existing `frontend/dist` assets are retained. `node_modules` is intentionally excluded from the release ZIP.

## V2.14.4.1 — Project Execution Tool Routing & Full Replan Repair

### Fixed
- Kept Project Management mutation tools available for explicit existing-project orchestration/replanning requests even when intent routing classifies the turn as `project_change_governance`; this prevents backend tools from being omitted from the current Main Agent tool registry and subsequently reported as `ToolNotFound`.
- Added an explicit `replace_existing` option to full Task Plan creation. When requested, existing Tasks are retired as `cancelled`, active assignments are closed, and replacement Tasks receive new IDs. Existing Task, Execution Job, QA and dependency records are retained for audit/history.
- Full-replan Task Plan snapshots contain the replacement Tasks rather than mixing retired Tasks into the new plan snapshot. Previous plan versions are marked `superseded`.

### Validation
- Backend: 367 passed, 4 subtests passed.
- Python compileall: passed.
- Frontend production build: not completed because Vite is not installed in the environment.

### Known limitations
- Automatic QA Agent dispatch after each Task execution remains outside this patch; QA review records and completion gates remain available through the existing QA workflow.

## V2.14.4.0 — Task-level QA & Completion Governance

### Added
- Added persisted Task QA metadata (`qa_required`, `qa_status`) and QA review records linked to Project, Task, Execution and Execution Job.
- Added QA review APIs for Task-level checks and project-level Integration, System, Regression and Delivery reviews. QA reviewers must be enabled QA Agents.
- Added a QA & Tests tab to Task Detail and a Project QA summary section to Execution.
- New Tasks require Task-level QA by default. Tasks that existed before this migration are grandfathered as `not_required` to avoid silently blocking active projects.

### Changed
- Task completion is gated by required QA passing and by successful latest Execution and Execution Job states.
- Main Agent's automatic result check no longer treats non-empty Specialist text as sufficient completion when Task-level QA is required; it leaves the Task under review with QA pending.
- Project-level Delivery QA cannot pass while any non-cancelled Task remains incomplete or any required Task-level QA remains unpassed.
- QA findings and evidence are persisted once and exposed for both Task detail and project-level monitoring.

### Fixed
- Prevented a Task from being marked Completed when its latest Execution Job or Execution record is interrupted, failed, cancelled or otherwise not successful.
- Prevented direct Task status updates and result acceptance from bypassing required QA.

### Validation
- Backend test suite: 365 passed, 4 subtests passed.
- Python compileall: passed.
- Frontend production build: not run; Vite is not installed in the build environment.

### Known limitation
- QA review persistence, validation gates and UI visibility are implemented. Automatic Main Agent dispatch of the QA Agent after each successful Specialist Task is not yet wired into the execution worker; QA reviews must currently be initiated through the QA review workflow/API. This is intentionally not represented as an automatically completed test.

## V2.14.3.1 — JSX Syntax Fix

### Fixed
- Fixed an invalid semicolon after the Task Plan `projectTasks.map()` JSX callback in `frontend/src/App.jsx`, which prevented Vite/OXC from parsing the application entry point.

### Validation
- Confirmed the reported malformed JSX closure is corrected in the packaged source.
- Frontend production build still needs to be run in the user's local environment.

## V2.14.3.0 — Project Status & Execution Workspace UI Refactor

### Added
- Added a persistent Project Status header shared across all Project Workspace tabs; removed the redundant Workspace title/subtitle row.
- Added unified lifecycle-derived English project status labels in Project detail and Projects list, with read-only automatic status refresh.
- Reworked Execution into Overview, Runtime Monitor and a single current Task Plan presentation.
- Moved Task Plan history behind an explicit Plan Change History control; historical snapshots remain read-only.
- Added Task detail tabs for Steps, Execution Jobs and Results, with execution attempts drawn from persisted recent execution records.

### Changed
- Removed the routine Execution Authorised indicator from the Execution summary UI.
- Replaced the old version-list-first Task Plan layout and vertically stacked recent execution feed with a hierarchical Task Plan and task detail flow.
- Automatic status polling updates in-memory UI state only and does not create activity log entries.

### Notes
- Runtime Monitor reports only fields currently exposed by persisted execution overview/team APIs. Model loaded state, detailed heartbeat telemetry and per-task structured step records are not fabricated when unavailable.
- Project list and detail status use the same lifecycle-derived display mapping; backend project list now includes lifecycle and active execution-run metadata.

### Validation
- Pending frontend production build and backend test suite.

## V2.14.2.2 — Main Agent Orchestration Recovery & Execution Start Fixes

### Fixed
- Fixed `UnboundLocalError: context_stamp` when starting or resuming a Project that already has a persisted Project Orchestration Context. The timestamp is now initialized before the existing/new-context branch.
- Increased the Main Agent reasoning-loop safety budget from 6 to a configurable default of 16 iterations (bounded to 8–32), independently of the tool invocation budget (configurable default 24, bounded to 12–64).
- Checkpoint data now records model iterations and tool invocations separately. Exhausting the model reasoning-loop budget is no longer reported as a tool-call limit.
- Added an explicit `reassign_all` option to the project start/resume tool. When requested, eligible `not_started` and `rework_required` tasks receive refreshed primary assignments after capability/tool validation; completed and in-progress tasks are not reassigned.
- Added a Main Agent directive for explicit project-wide replan/reassignment requests: inspect authoritative orchestration context, tasks and available Agents; do not bypass dependency validation or mark work complete without evidence.

### Preserved / Scope
- The existing Task Plan writer remains additive and reuses tasks by name; this patch does not silently delete or overwrite existing task records. A true full replacement of an existing Task Plan remains a separately governed operation.
- Project execution remains asynchronous and serial; Specialist dispatch continues through persisted execution jobs.

### Validation
- Backend full test suite: 361 passed, 4 subtests passed.
- Python compileall: passed.
- macOS + Ollama end-to-end execution and frontend production build: not run in this environment.

## V2.14.2.1 — Ollama Post-Inference Runtime Verification Hotfix

- Fixed a false Main Agent failure when Ollama unloads a model immediately after a successful `/api/chat` request. A post-inference status of `loaded=false` / `actual_runtime_context=null` is now treated as an unavailable observation, not a confirmed context mismatch. The request's explicit `options.num_ctx` remains authoritative for that completed inference.
- Retained fail-fast behavior when Ollama reports a loaded runner with a known context window that differs from the configured profile.
- Applied the same verification semantics to Main Agent, Specialist Agent, Team Planner and conversation-summary inference so model eviction cannot break otherwise successful operations in those paths.
- Added regression tests for immediate model unload and unknown post-inference context, while retaining the confirmed-mismatch rejection test.

### Validation
- Backend full test suite: 360 passed, 4 subtests passed.
- Python compileall: passed.
- macOS + Ollama end-to-end execution and frontend production build not run in this environment.

## V2.14.2.0 — Main Agent Orchestration & Isolated Task Execution Contexts

- Added a persisted Project Orchestration Context owned by Main Agent, plus a read-only `get_project_orchestration_context` Tool so Main Agent can inspect bounded authoritative Project state without replaying full Chat history.
- Added durable per-attempt Task Execution Jobs, independent Context IDs, task-only message transcripts, input/output artifact references and execution checkpoints.
- Specialist Task sessions use their own execution-job identity and do not load or replay the user's Project Chat transcript. Each Task receives only its own instructions, task-specific resources, shared read-only Project Prompt and explicitly declared dependency artifacts.
- Added structured artifact handoff from completed prerequisite Tasks to dependent Tasks; Task outputs are recorded against their own execution jobs.
- Kept current execution serial while making Task Jobs and Contexts independent for a future parallel scheduler.
- Strengthened Main Agent instructions: it alone interprets project intent, formulates structured tool operations, reviews backend results, determines subsequent actions and composes user-facing responses. Backend tools remain bounded executors, not alternate decision or conversation agents. Project-wide replan/reassign/start commands now use the persisted Project Orchestration Context plus a bounded recent-history window rather than replaying the full Project Chat transcript.
- Added migration v022 for orchestration contexts, isolated Task contexts, execution jobs, per-job messages and checkpoints.

### Validation
- Backend full test suite: 358 passed, 4 subtests passed.
- Python compileall: passed.
- macOS + Ollama end-to-end execution and full frontend production build not run.

# Changelog

## V2.14.1.0 — Unified Project Execution Workspace & Async Dispatch

- Consolidated Task Plan, complete task register, dependency analysis, assignments and execution history into one Project Execution page; removed the duplicate Tasks navigation page.
- Replaced manual Refresh Analysis dependency with a unified Refresh action and six-second live synchronization while Execution or Team is open. Refresh reads persisted state; it does not create tasks.
- Project Team now displays the persisted primary Specialist assignments and their task allocation, even when no separate formal Team record exists. Formal Team membership remains separately labelled.
- Moved Specialist dispatch out of the Main Agent tool request into a background serial worker. Execution start now returns queued state promptly, preventing the 120-second tool timeout and the subsequent duplicate-call dead end. Persisted active runs are re-queued automatically after application restart.
- Made repeated start/resume and task-list tool calls safe for idempotent recovery. Fixed the list_project_tasks tool contract to return an object rather than a raw list.
- When a local model supplies parent_task_key but omits an explicit dependency array, the backend materialises those parent links as finish-to-start dependencies; explicit dependency arrays remain authoritative. Added migration v021 to backfill legacy projects that have parent_task_id hierarchy but no dependency graph.
- Improved Project execution status reporting so queued dispatch is not misreported as a failed start.

### Validation
- Backend full test suite: 352 passed, 4 subtests passed.
- Python compileall: passed.
- Frontend JSX/TypeScript transpilation syntax check: 0 diagnostics.
- Vite production build not run because frontend dependency installation did not complete in this environment.
- macOS + Ollama end-to-end execution not run.

## V2.14.0.0 — Conversational Autonomous Project Execution

- When the Product Owner explicitly starts a Project with no formal Tasks, Main Agent now creates the initial actionable Task Plan from the approved objective and scope without asking for a second confirmation.
- Initial Task Plan version 1 is automatically approved under the already-recorded Execution authorization; later rolling-plan revisions remain governed separately.
- The execution-start tool contract now directs Main Agent to create a missing initial Task Plan before starting/resuming the workflow, avoiding the empty-task dead end.
- `not_assessed` data readiness is treated as an assessment state rather than a universal blocker. Synthetic/demo data tasks may proceed; tasks requiring genuinely missing external resources remain specifically blocked while independent tasks continue.
- Main Agent instructions and execution orchestration now handle routine dependency analysis, team formation, Specialist assignment and internal task-result checks automatically; successful non-empty results with recorded completion criteria are auto-accepted by Main Agent, and the workflow tool continues serially through dependency-ready tasks without a user review prompt. Product Owner authority remains for material scope changes, permissions, irreversible/external actions and final acceptance.

## V2.13.3.0 — Conversational Project Execution Authorization

### Changed
- Treat the user's explicit "start execution" instruction as the Product Owner Execution Authorization; do not ask for a second confirmation.
- Automatically activate the initial P4 candidate on first execution start when no P4 version has ever been active. Later P4 revisions remain governed and are not silently activated.
- Automatically approve Task Plan versions created after Execution Authorization has been recorded.
- Automatically approve a generated Team Plan only when Execution is authorized and all Agent/model/Tool/permission checks pass with zero unresolved capability gaps.
- Updated Main Agent instructions to complete routine project planning and staffing through dialogue without redundant manual approval prompts; material scope changes and readiness gaps remain escalated.

### Validation
- Backend regression tests cover initial P4 activation and authorization-aware Task Plan approval.
- Full backend test suite and Python compilation are run for this release.

## V2.13.2.5 — Proposal-Optional Project Initiation Repair

### Fixed
- Prioritised new-project Discovery routing over broad project-inquiry keywords. Requests that mention a project plan or task plan no longer get misclassified as questions about an existing Project.
- Removed Proposal and Proposal-ID as mandatory prerequisites for formal Project creation. Discovery-baseline confirmation no longer auto-creates a Proposal. Proposal-only approval remains an optional path; an Initiation Package is optional unless the user explicitly submits one for package approval.
- Added a Proposal-free Project authorization path backed by persisted Chat workflow state. A short “确认” / “YES” is actionable only while a specific Project-creation authorization is pending in that Chat.
- Created the Project, lifecycle record, Discovery link, Chat binding, business context and authorization evidence in one database transaction. Creation is idempotent and leaves Execution unauthorized.
- Invalidated a pending Project-creation decision when the user sends a non-affirmative follow-up, preventing stale approval from being reused after plan changes.
- Updated Main Agent instructions and Proposal tool descriptions so ordinary Project initiation does not create a Proposal or demand a Proposal ID.

### Preserved
- Product Owner authorization is still mandatory before formal Project creation.
- Project creation does not authorize Execution, create executable Tasks, or assign Specialists. Execution remains a separate Product Owner decision.
- SQLite write access remains unavailable to Agents; Project writes go through backend services.
- Proposal-specific workflows and Initiation Package validation remain available when explicitly requested.

### Validation
- Full backend suite: 339 passed, 4 subtests passed.
- Python compilation: passed.
- Schema migration v020 adds an optional Project link to Discovery; existing Proposal and Project records are preserved.

## V2.13.2.4 — Project Initiation Routing and Chat Action Contract Fixes

- Fixed the chat-card validation action so its API response includes the validated Initiation Package instead of returning only a generic success flag.
- Recognised the explicit Product Owner command “创建正式 Project / 创建正式项目” as a formal project-initiation approval instruction.
- Routed explicit formal Project creation wording into the Initiation workflow instead of allowing it to fall through to ordinary conversation classification.
- Added regression coverage for the validation response contract and formal Project confirmation wording.

### Validation
- Full backend suite: 332 passed, 4 subtests passed.
- This is a focused V2.13.2.4 hotfix. It does not claim completion of the broader V2.14.0.0 governance architecture workstreams.

## V2.13.2.3 — Permanent Predefined Agent Cleanup

- Changed predefined Specialist deletion from a reversible tombstone to permanent removal of the role Markdown and runtime override.
- Added startup migration that permanently purges predefined Agents marked as removed by older releases, with a one-time backup of the runtime JSON.
- Removed the Removed Predefined Agents restore section and its frontend state/actions.
- Removed the predefined-Agent restore API endpoint; Main Agent remains protected.
- Kept historical database Agent identity rows intact so existing project/task records remain readable.
- Added regression tests for permanent deletion and legacy tombstone cleanup.

## V2.13.2.2 — Agent Configuration Consolidation

- Centralised Agent workspace and runtime configuration paths so Agent Management, team planning, project dispatch and Agent runtime resolve the same state directory.
- Added case-insensitive unique-name validation for Specialist Agents and reserved the `Main Agent` name.
- Added deterministic cleanup of legacy duplicate custom Agent names; predefined profiles take priority and the original runtime JSON is backed up before cleanup.
- Applied the configured `OLLAMA_MODEL` as the default model for predefined Specialists without a dedicated model default.
- Added the missing Excel Specialist database identity to the built-in seed set; existing databases receive it additively on startup.
- Consolidated duplicate built-in database identities by role, redirecting declared foreign-key references to the oldest identity and making the built-in seeder idempotent by role.
- Documented Agent configuration ownership, role IDs, database identity mapping and safe cleanup rules.

### Validation
- Backend tests: 327 passed, 1 deselected, 4 subtests passed. The deselected test `test_chat_action_card_can_submit_and_approve_package_once` fails identically against the unmodified uploaded baseline.
- Frontend build could not be verified in this Linux environment because the archived `node_modules` lacks the platform-specific Rolldown native binding.


## V2.13.2.1 — Specialist Agent Editor UI Refinement

- Reworked the Specialist Agent modal into a structured, scrollable editor with a persistent header and action footer.
- Replaced loose capability checkbox rows with responsive capability cards, risk labels, and inherited-tool summaries.
- Grouped direct tool grants and explicit deny rules into separate responsive grids.
- Added a consolidated effective-permissions summary for inherited, direct, denied, and effective tools.
- Improved field alignment, modal spacing, and mobile layout.

# Changelog
## [2.14.4.2] - 2026-12-11

### Fixed
- Prioritize explicit operations on the Project already bound to the current Chat over broad new-project / Discovery wording.
- Prevent automatic Discovery creation in a Chat that is already bound to a formal Project.
- Ensure full Task Plan replanning requests route to Project Management / Execution tools instead of the Discovery toolset.
- Capture a bounded Ollama HTTP error response body in runtime logs without logging the user prompt, so upstream HTTP 500 failures can be diagnosed from the next run.

### Diagnostics
- Preserve the existing Ollama HTTP failure behavior; the routing defect is fixed independently. HTTP 500 root cause still requires the Ollama server-side error body/logs.


## [2.13.2.0] - 2026-12-10

### Added
- Specialist Agent Management: custom and predefined Specialist Agents can be removed from the active team; predefined role templates are preserved and can be restored from the UI.
- Agent editor now opens in a modal dialog instead of expanding inline on the management page.
- Role Instructions (P2) remain editable in the modal and are saved with the Agent configuration.
- Added a visible Removed Predefined Agents section with one-click restore.

### Changed
- Agent deletion now uses a tombstone list for predefined roles in `specialist_agents.json`; role Markdown files are never deleted.
- Agent management API exposes removed predefined roles and supports restoring them.

### Tests
- Added Agent Registry tests for removing/restoring predefined agents and creating/deleting custom agents.

## [2.13.1] - 2026-12-10

### Fixed
- Fixed startup dependency reconciliation for existing Python virtual environments. The launcher now detects changes to `backend/requirements.txt`, installs missing/updated dependencies, and verifies the Excel runtime dependency (`openpyxl`) before starting the backend.
- Prevented stale `.venv` environments from silently skipping dependencies added by a newer release.

### Validation
- `bash -n START_LOCAL_AGENT.command`: passed.
- Startup dependency hash/marker logic: statically verified.
- Runtime installation against the user's macOS environment was not available in this build environment.

---

## [2.13.0] - 2026-12-10

### Added
- Added a project-scoped Excel workbook executor for Specialist Agents with the `excel_processing` capability. Workbooks are written only beneath `AgentWorkspace/workspaces/{project_id}/artifacts/`.
- Added workbook inspection for QA, returning worksheet names, dimensions, formula counts and bounded sample rows.
- Added an `excel_specialist` role prompt and an assignable `quality_assurance` capability for read-only workbook inspection.

### Fixed
- Specialist responses containing tool-call-shaped JSON in ordinary `message.content` are now rejected as failed execution. Only native `tool_calls` can trigger tools; an unexecuted JSON request can no longer be recorded as successful Specialist work.
- Added validation for Excel filenames, project scope, worksheet counts, row dimensions and path traversal.

### Preserved
- Six-layer Prompt architecture (P1-P6), eight-stage Project Lifecycle, Proposal approval, Project execution authorization and rolling planning.
- Formal Project Task execution continues to use persistent Task IDs, execution rows, result records and review gates. The new workbook tools are available only in project-scoped Specialist runtime.

### Validation
- Added six regression tests covering workbook creation/inspection, project-path restrictions, default Excel/QA Specialist configuration, runtime tool exposure and rejection of non-native tool-call JSON.
- Full backend suite: 314 passed, 1 failed, 4 subtests passed. The single failure is the existing `test_chat_action_card_can_submit_and_approve_package_once` (`KeyError: 'package'`), which also failed on the unmodified V2.12.1 baseline (309 passed, 1 failed, 4 subtests passed).
- `python -m compileall -q backend`: passed.
- Live Ollama multi-Agent project execution and frontend build were not run in this environment.
- Discovery's model-led requirement-analysis progression and Chat Attachment-to-Specialist resource transfer remain known follow-up items; this release does not claim those paths are fully repaired.

---

## [2.12.1] - 2026-12-10

### Fixed
- Added explicit `workspace_analysis` routing for workspace-scoped CSV analysis and forecasting requests; these requests are classified as temporary analytical work, not ordinary chat or formal Project initiation.
- Added deterministic recursive discovery of the newest CSV under the authorised `workspaces/` subtree, with symlink/hidden-path exclusions and bounded CSV schema/sample inspection.
- Added backend resource-discovery preflight so Main Agent receives the selected file path, modification time, column names and sample rows before model inference, avoiding model-led directory probing.
- Disabled the default SQLite query tool for workspace CSV analysis turns to prevent the model from treating the LocalAgentUI system database as the business dataset.
- Added explicit execution instructions to use workspace file evidence, avoid guessed SQLite tables, and keep Proposal/Project governance separate from one-off analysis.

### Preserved
- Six-layer Prompt architecture (P1-P6), eight-stage Project Lifecycle, rolling planning, approval gates and execution authorization boundaries.
- Existing tool invocation limits; this repair reduces unnecessary model-led discovery rather than simply increasing the call budget.

### Validation
- Workspace routing, CSV discovery/inspection and workspace tool registration regression tests added.
- Targeted routing/workspace regression tests: 32 passed; `python -m compileall -q backend`: passed.
- Full backend suite: 309 passed, one pre-existing failure confirmed on the unmodified V2.12.0 baseline (`test_chat_action_card_can_submit_and_approve_package_once`). Full suite excluding that known failing module: 297 passed, 4 subtests passed.
- Live Ollama end-to-end execution and frontend build were not run in this environment.

---

# Changelog

## [2.12.0] - 2026-12-09

### Added
- Added a persistent Discovery workflow controller with an ordered nine-stage initiation workflow, stage checkpoints, events, idempotent transitions, and recovery state.
- Added Discovery workflow inspection and deterministic next-action endpoints at `/api/discoveries/{discovery_id}/workflow` and `/api/discoveries/{discovery_id}/next-action`.
- Added semantic decision states (`CONFIRMED`, `DELEGATED_TO_ANALYSIS_TEAM`, `PENDING_USER_INPUT`, `NOT_APPLICABLE`, `CONFLICTED`, `PROPOSED`, `SUPERSEDED`) while retaining legacy storage compatibility.
- Added bounded structured Discovery context assembly for the Main Agent.

### Changed
- New Discovery records now create their persistent workflow run automatically.
- Discovery progress is synchronized from persisted evidence before model inference and after relevant Discovery tool operations.
- Active Discovery turns explicitly expose governed Discovery tools through tool-query routing.
- Main Agent context now includes compact workflow and semantic decision state rather than serializing the entire Discovery and registry without a bound.

### Governance
- Discovery readiness, Proposal approval, formal Project creation, and execution authorization remain separate gates.
- Workflow synchronization never marks Discovery ready or creates/approves a Project by inference alone.
- P1-P6 prompt layers and the eight-stage Project Lifecycle are retained.

### Validation
- Backend unit and integration test suite: 223 tests passed.
- `python -m compileall -q backend`: passed.
- Fresh-database migration to schema v19 and SQLite `integrity_check`: passed.
- Live Ollama end-to-end scenario was not run in this build environment; it requires the user's local model runtime.
- Frontend build not run because `frontend/node_modules` is not present in the supplied source package.

---

## [2.11.5] - 2026-12-09

### Fixed
- Chat deletion now removes chat-scoped business context, conversation workflow state, and workflow checkpoints in the same database transaction as the Chat record.
- Chat-owned rows with cascading foreign keys (messages, summaries, chat memory, compaction history, and turn idempotency records) are removed with the Chat.
- Durable workspace, execution evidence, Discovery, decision registry, usage, and project knowledge records are preserved and detached from the deleted Chat where applicable.
- Project workspace navigation state is cleared before the Chat is deleted.

## [2.11.4] - 2026-12-09

### Fixed
- Added a persistent Business Decision Registry linked to each Discovery, independent of chat-history summaries and context compaction.
- Persisted decision values, status, authority, user evidence and source Chat; confirmed decisions cannot be silently overwritten by later model drafts.
- Distinguished confirmed decisions from delegated decisions. Delegated requirements and acceptance criteria are assigned to the analysis team and are not treated as missing user input.
- Injected the active or converted Discovery and its Decision Registry into Main Agent runtime context, so truncated chat history does not erase project decisions.
- Normalised legacy/string Discovery requirements, expected outputs and acceptance criteria into the backend's structured schema. Added a compatibility mapping for `data_source_decision` without allowing it to select a resource.
- Added explicit routing for owner phrases such as “确认立项” and “按照这个先立项”. When the Discovery is complete and has assessment evidence, the backend creates and links a Proposal draft with a generated ID.
- Kept Proposal creation separate from formal Project approval and execution authorisation.
- Removed Qwen-style embedded `<think>` content from final model Content when the model emits reasoning markers despite `think=false`; structured Tool Calls remain intact.

### Preserved
- Six-layer Prompt architecture (P1-P6), eight-stage Project Lifecycle, existing permission boundaries, Product Owner approval gates and formal Project authorisation.
- User confirmation creates only a Proposal draft; it does not create a formal Project, tasks, assignments or execution authorisation.

### Validation
- Added regression tests for decision persistence, confirmed-decision protection, delegated authority, Discovery field normalisation, initiation routing, Proposal linkage and embedded Thinking filtering.

## [2.11.3] - 2026-12-09

### Fixed
- Main Agent `num_predict` is now derived from the selected model's persisted Output Token Reserve instead of an independent 2,048-token default.
- Per-call generation is bounded by the configured runtime context window, estimated prompt size, and a 512-token safety margin.
- Model policy logs now report the effective `num_predict`, configured output reserve, estimated input tokens, and runtime context for diagnosis.

# Changelog

## [2.11.2] - 2026-12-09

### Added
- Backend-driven Discovery progression after a user-selected data source has a persisted assessment.
- Deterministic draft population for business objective, analysis requirements, expected outputs, acceptance criteria, and conditional feasibility.
- Reuse of explicit resource-selection confirmation as Discovery baseline evidence, without treating it as project approval.
- Structured Discovery progression diagnostics with updated fields and remaining validation gates.
- Regression tests for automatic progression and the no-assessment guard.

### Changed
- Discovery no longer depends on an additional Main Agent tool-selection round trip to persist standard draft fields after data assessment.
- The workflow remains in feasibility review; this automation does not mark Discovery ready, create a Proposal, or authorize a Project.

### Safety and governance
- Assessment evidence and resource selection remain backend-owned operations.
- User approval and formal project authorization gates remain unchanged.
- Feasibility is recorded as conditional until model validation and data suitability are actually demonstrated.

## 2.11.1.13 - Discovery Execution Routing and Thinking Budget

### Fixed
- Route every active/new Project Discovery turn through `tool_query` by exposing Discovery workflow capabilities to the intent router. Previously, the conversation router could correctly identify `new_project_discovery` while the execution router classified the same turn as `direct_response`, leaving Discovery tools registered but the Main Agent instructed to answer conversationally.
- Keep automatic Thinking disabled while callable tools remain available, including after earlier tool results. Automatic Thinking is reserved for complex synthesis turns after tool dispatch is exhausted. Explicit `LOCAL_AGENT_MAIN_THINK_MODE=on|off` overrides remain authoritative.

### Preserved
- Six-layer Prompt architecture, Discovery lifecycle and readiness gates, explicit user confirmation requirements, Proposal/Project approval boundaries, and existing tool contracts.

### Validation
- Added regression coverage for active Discovery routing and automatic Thinking policy.
- Targeted tests: 25 passed.

## 2.11.1.12 - Main Agent Output Classification and Response Gating

### Fixed
- Buffer Main Agent model Content until the orchestration turn is validated; intermediate planning prose and content attached to tool turns are no longer streamed or persisted as user-facing partial responses.
- Classify model-turn protocol outcomes as Action (structured Tool Calls), Response (complete Content), Incomplete (generation-limit termination), or Empty.
- Treat `done_reason=length` with Content or without Content but no Tool Call as incomplete. Retry once with Thinking disabled and a concise action-or-response recovery instruction; if still incomplete, return a clear failure instead of presenting truncated internal narration as a successful answer.
- Stream only the finalized user-facing answer after orchestration and post-processing complete.
- Strengthen Main Agent prompt guidance to distinguish internal planning, actual Tool Calls, verified execution results, clarification, approval requests, and user-facing status updates.

### Preserved
- Six-layer Prompt architecture, existing tool contracts, Project lifecycle, Product Owner approval boundaries, Specialist dispatch governance, and existing database schema.

### Validation
- Added protocol-classification regression tests and ran targeted plus full backend test suites.

## 2.11.1.11 - Thinking Policy and Empty-Response Recovery

### Fixed

- Added explicit task-aware Thinking control for Main Agent Ollama requests. Tool-selection turns default to `think=false`; complex synthesis may enable Thinking after tool evidence is available.
- Added `LOCAL_AGENT_MAIN_THINK_MODE=auto|on|off` override, defaulting to `auto`.
- Preserved Ollama `done_reason` and Thinking character counts as diagnostics without exposing or persisting Thinking text.
- Redacted Thinking text from inbound Ollama payload logs; only Content and structured Tool Calls enter the application response contract.
- Replaced the empty-response retry that appended a blank assistant message and synthetic user message with one same-context retry using Thinking disabled.
- Configured rolling conversation summaries to run with Thinking disabled and a bounded 1,024-token output budget.

### Validation

- Added regression tests for top-level native `think` payload handling, `done_reason` propagation, Thinking redaction, and streamed response normalization.

### Notes

- This patch does not change the six-layer Prompt architecture, Project lifecycle, approval boundaries, or persisted Runtime Context settings.
- The default per-iteration `num_predict` ceiling remains configurable and unchanged; this patch addresses hidden Thinking consuming the budget before Content or Tool Calls are produced.

# Changelog

## [2.11.1.10] - 2026-12-08

### Changed
- Reduced Main Agent role prompt repetition while preserving Product Owner authority, lifecycle gates, project-record semantics, routing, capability governance, and truthful reporting.
- Tightened System Core wording to reduce overlap with the Main Agent role prompt without weakening runtime permission boundaries.
- No changes to database schema, project lifecycle behavior, tool contracts, or runtime token-budget logic.

## [2.11.1.9] - 2026-12-08

### Added
- Added structured transport payload tracing in `payload.jsonl`: validated frontend Chat request/response JSON, outbound SSE events, exact native Ollama request JSON, raw Ollama response chunks, normalized model responses, and Main Agent tool call/result payloads.
- Added payload-size limits and credential-pattern redaction. Payload capture is opt-in in logging configuration and enabled by the diagnostic launcher.
- Added request/chat/execution correlation fields to captured transport events.

### Notes
- Payload logs can contain private prompts, conversation history, tool schemas, and tool results. Disable payload capture after diagnostics and protect the log directory.

## [2.11.1.8] - 2026-12-08

### Fixed
- Recognise Chinese “建立项目” wording as a new-project Discovery request, preventing the conversation router from incorrectly classifying this common project-initiation phrasing as general chat.
- Run synchronous tool handlers in worker threads so long-running file/database operations do not block the FastAPI event loop.
- Add a configurable per-tool execution timeout (`LOCAL_AGENT_TOOL_TIMEOUT_SECONDS`, default 120 seconds) with explicit start/completion/timeout diagnostics.
- Add execution-stage and Ollama streaming progress diagnostics, including chunk counts, elapsed time, and returned usage metrics.
- Bound each Main Agent generation to 2,048 output tokens by default (`LOCAL_AGENT_MAIN_MAX_OUTPUT_TOKENS`), configurable for hardware and task requirements.

### Preserved
- Ollama runtime Context remains controlled by the existing model configuration; no forced change to 16K/32K.
- Model unload-after-turn behaviour is unchanged.
- Original chat messages and tool results remain persisted.

# Changelog

## [2.11.1.7] - 2026-12-07

### Fixed
- Preserve all user and assistant conversation messages while compacting oversized historical tool-result bodies only in model replay; complete originals remain unchanged in SQLite.
- Calculate conversation-history budget against the actual replay representation, avoiding false context overflow caused by counting full durable tool payloads that are abbreviated before inference.
- Preserve assistant tool-call records and matching tool-result IDs so tool-call chains remain structurally valid.
- Add request context diagnostics for compacted tool-result count and original/replayed tool-result token estimates.

### Tests
- Added regression coverage for a short, three-user-turn conversation with oversized CSV/tool outputs.
- Added coverage confirming small tool results and tool-call linkage remain unchanged.


## [2.11.1.6] - 2026-12-07

### Fixed
- Bound conversation compaction to a single 60-second inference attempt; after failure, apply a per-Chat cooldown and preserve original history for the existing safe fallback.
- Prevent a second forced compaction attempt in the same failure window, avoiding repeated multi-minute stalls.
- Block further retries of the same tool after two failures in a single Main Agent turn, while allowing one recovery attempt with authoritative lookup results.
- Make Discovery candidate lookup for `file` include registered CSV datasets, and allow exact uploaded filenames to resolve to their authoritative resource IDs.
- Clarify that Discovery must list candidates first and use the returned resource ID rather than inventing IDs from filenames.

### Changed
- Kept the model unload policy unchanged; model unloading is not used as the primary latency fix.

### Validation
- Added regression tests for single-attempt Compaction timeout/cooldown, CSV candidate visibility, and filename-to-resource-ID resolution.
- Original Chat messages remain stored; no user database is modified by this release.


## [2.11.1.5] - 2026-12-07

### Fixed
- Avoid double-counting the active user message and its attachment snapshot in rolling-compaction estimates.
- Retry one compaction read timeout and provide a disclosed recent-history fallback while preserving all original messages in SQLite.
- Replace raw CSV prompt injection with bounded structured profiling and sample rows.
- Separate P5 Session/Task Context from P4 Project Context in Context breakdown; no-project placeholder P4 reports zero active Project Context.

### Validation
- Added regression tests for CSV profiling and P4/P5 context classification.
- Token counts remain estimates; unmeasured tool-schema and attachment categories are not fabricated.

## [2.11.1.4] - 2026-12-07

### Added
- Hybrid Conversation Intent Router with six business-intent categories.
- Independent, persisted Project Discovery records and Chat workflow state.
- Discovery lifecycle, requirements, expected outputs, data-source decisions, assessments, feasibility, acceptance criteria and confirmation records.
- Explicit cross-Chat Discovery search and resume.
- Discovery REST endpoints and backend Initiation readiness gate.
- CSV profiling for selected Discovery resources, including measured row counts, sampled missingness, numeric columns and detected business-date ranges.
- Per-turn duplicate tool-call protection, invocation budget and workflow checkpoint fallback.

### Changed
- Broad new-project requests now enter Discovery instead of immediately exposing Proposal and Initiation Package tools.
- Existing Project inquiry intent activates read-only Project management capabilities.
- Global Resource Registry entries are treated as candidates only; explicit user selection is required before Discovery assessment.
- Proposal creation through the public API requires a Discovery that passed the backend readiness gate.
- Main Agent receives the current conversation route and Discovery-specific governance instructions.

### Preserved
- V2.11.1.3 Initiation Package validation, Formal Approval and Execution Authorisation separation.

### Notes
- Detailed Discovery profiling currently supports CSV resources. Database and Excel profiling remain outside this implementation.
- Intent routing is advisory; persisted backend workflow state and validation remain authoritative.

## [2.11.1.3] - 2026-12-07

### Fixed
- Readiness now requires backend-verifiable evidence references to persisted Resource Registry or successful execution-evidence records; descriptive text alone is rejected.
- Require all three Readiness dimensions and strengthen Business, Data and Technical Scope validation.
- Preserve the original user request and map confirmed requirements to exact deliverables in the Initiation Package.
- Separate Draft persistence from backend validation and Ready status; add a dedicated validation tool/API and Chat card action.
- Require Formal Project Approval to match a pending approval request for the exact Initiation Package ID and version; disable Proposal-only legacy approval.
- Validate project dates dynamically and reject past dates unless explicitly marked as historical.
- Add read-only Pre-Initiation dataset registry discovery and clarify that ordinary Specialist Dispatch remains disabled before approval.
- Correct Proposal draft review labels and surface backend validation errors in the Initiation Package card.

### Validation
- Full backend regression suite: 166 tests passed.
- Frontend build not run because `frontend/node_modules` is not included in the source package.
- No database migration required.

## 2.11.1.1 - Chat-first Project Initiation Testing

- Added a chat-first Project Initiation workflow: Main Agent can create a Proposal, save the complete Initiation Package and submit it in the same conversation turn using the returned Proposal ID.
- Added a persisted-data review card in Chat showing Business/Data/Technical Scope, Readiness, Plan, Team/Resources, Deliverables and Risks.
- Added chat-card actions to submit the package, request changes with a user comment, and approve the complete package once.
- Added package snapshot fingerprint validation to prevent stale chat cards from submitting or approving changed content.
- Fixed Proposal retrieval to decode the Initiation Package using its dedicated service decoder.
- Added a Project Initiation quick prompt to the Chat welcome screen.
- Preserved the explicit separation between Project Initiation approval and Execution Authorization.

## 2.11.1 - Project Initiation Package & Single Approval

### Added
- Added V016 database migration for versioned Project Initiation Packages, immutable Project Baselines and baseline item snapshots.
- Added Project Initiation Package service and API operations to save, retrieve and submit a complete package for one Product Owner decision.
- Package validation requires Business, Data and Technical Scope, Readiness, Project Plan, Resource Analysis, Team Plan, Deliverables, Risks and Acceptance Criteria.
- Readiness must be `ready` or `partially_ready` with no blocking items before submission; UNKNOWN and BLOCKED cannot be submitted.
- A single proposal approval now materialises all three Scope versions as approved, stores the approved Task Plan, marks the Team Plan owner-approved, and creates an immutable Project Baseline.
- Added `GET /api/v1/projects/{project_id}/baseline` to retrieve the active approved baseline.
- Updated Main Agent role instructions for Plan First / Approve Once / Execute with Governance.

### Changed
- Scope components can no longer be independently submitted or approved through the Project Scope API. They are approved as part of the Initiation Package.
- A package pending Product Owner approval cannot be edited. A requested revision creates a new package version and preserves the prior submitted version.

### Compatibility
- V001–V015 remain unchanged. Legacy formal Proposal approval remains available when no Initiation Package exists.
- Project execution authorisation remains a separate governance gate after formal Project approval.

### Validation
- Added V2.11.1 tests for package completeness, readiness gating, single approval, Scope materialisation, baseline creation, Team Plan approval, pending-package locking and change-request versioning.
- Python compilation passed. The complete backend suite reports 220 passed; three pre-existing Chat integration tests were excluded because their fake HTTP client does not implement the Ollama runtime verification interface. The focused initiation, Scope, Proposal lifecycle and Prompt tests pass.
- Frontend build was not run because frontend dependencies (Vite/node_modules) are not present in the source package; no frontend source files were changed in this increment.

## 2.11.0 - Project Management Architecture Foundation (V015)

### Added
- Added database migration V015 for versioned Business, Data and Technical Project Scopes.
- Added scope lifecycle states: draft, pending approval, approved, changes requested and superseded.
- Added immutable approved Scope snapshots, protected approved history from deletion, and enforced valid status transitions at database level.
- Added Data Scope provenance to project data requirements, including required/optional priority and validation metadata.
- Added Project Scope service operations and versioned Project Scope API endpoints for create, list, retrieve, submit, approve and request changes.

### Compatibility
- Existing V001–V014 migrations remain unchanged; V015 is additive.
- Existing data requirement creation remains compatible when no Scope version is supplied.
- Existing resource registry and binding behavior remains available.

### Validation
- Added V015 migration and Scope lifecycle tests.
- Focused Project Scope, Resource Registry, Persistent Workflow and Project Orchestrator tests passed (21 tests).

### Implementation Status
- This is the first implementation increment of the agreed Project Management architecture. Readiness Assessment, Planning Provenance, Change Governance, Lifecycle Phase and Task Readiness remain scheduled for subsequent increments.

## 2.10.8.7 - Fix Team Formation Chat Finalization

### Fixed
- Initialized the Chat turn's model cleanup target independently of the generic LLM routing branch.
- Project Team Formation now records the configured Main Agent model before invoking the Team Planner, allowing the shared finalizer to unload the correct runtime after planner execution.
- Guarded final runtime cleanup so non-model action routes cannot raise `UnboundLocalError` when no model was selected.
- Kept token-usage persistence safe for specialized routes that do not populate model context statistics.

### Root Cause
- V2.10.8.6 correctly intercepted the Team Formation intent and started the Team Planning service.
- The planner path bypassed the generic LLM branch where `selected_model` was previously assigned.
- Chat finalization nevertheless referenced `selected_model` unconditionally, causing the request to fail after the planner work.

### Validation
- Added a regression test asserting model initialization for the Team Formation route and guarded cleanup.
- Re-ran focused Chat, Team Formation, Project Workspace, Project Detail and Ollama Runtime tests.
- Python compilation and launcher shell syntax checks passed.

## 2.10.8.6 - Ensure Team Formation Chat Requests Reach the Updated Backend

### Fixed
- The launcher now compares the running backend's `/api/status` version with the on-disk `VERSION` before reusing port 8000.
- When the listener belongs to this project but is running stale code, the launcher gracefully restarts only that verified project backend; unrelated processes are never terminated.
- Added explicit structured events for Team Formation intent interception, service start, successful persistence, and failure.
- Team Formation Chat responses now include the persisted Team Plan ID so the user can distinguish a real backend operation from a natural-language suggestion.
- Expanded routing tests for Chinese and whitespace variants of the request "安排一下 team".

### Validation
- Added/updated tests for Team Formation intent recognition and persisted-plan response formatting.
- The launcher remains conservative: it only restarts a process whose working directory and command identify this LocalAgentUI project.

### Notes
- This release addresses the likely stale-backend condition observed when source files were updated while an older `backend.run` process remained active.
- Team Plan generation remains a draft operation. It does not create formal Team Members or dispatch tasks.

## 2.10.8.5 — Route Chat Team Requests Through Project Team Planning

### Added
- Recognise explicit Project Chat requests such as “安排一下 team” as a Team Formation planning action instead of returning an unverified natural-language staffing suggestion.
- Route the request through the existing Project Team Planning service, which reads the latest approved Task Plan, checks registered Specialist Agents, capabilities, models, Tools and permissions, and persists a versioned draft Team Plan.
- Record execution evidence for successful and rejected Chat-triggered Team Plan requests.
- Refresh the Team Workspace state after a successful Chat-triggered planning request so the saved plan appears without reopening the Project.

### Governance
- Chat confirms only the Team Plan generation that the backend persisted. It explicitly states that formal Team Membership has not yet been created and no tasks were dispatched.
- Product Owner review/approval and the existing formal team creation flow remain separate steps.
- Requests without a bound Project are not allowed to guess a target Project.

### Fixed
- Team Workspace empty-state text now distinguishes “Resource Analysis not started” from “Team Plan generated but formal Team not yet established.”

### Validation
- Added tests for Chinese/English Team Formation intent recognition, negative intent, and accurate persisted-plan versus formal-team response wording.

## 2.10.8.4 - Project Detail Loading and Team Formation State Fixes

### Fixed
- Project Detail initialization no longer invokes the Team Planner model when a Team Plan does not yet exist. Opening a project uses read-only data requests; Resource Analysis starts only when the user explicitly selects **Generate Team Plan**.
- Project Detail secondary records are loaded concurrently, the previously selected project Chat is loaded independently, and missing Project Prompt initialization is now an explicit user action rather than a page-load write.
- The Team page now distinguishes task assignment from formal team membership and clearly reports when the project has not yet established a formal team.
- Team Plan generation is disabled until the latest Task Plan version is approved.

### Validation
- Added a regression test ensuring Project Detail loading does not call the Team Planner inference endpoint and that model-backed analysis remains behind the explicit user action.
- Added a regression test for the Team page's formal-team and Task Plan readiness messaging.

### Notes
- No database migration or existing project data changes are required.
- Project Detail loading must not trigger Ollama inference; explicit analysis actions continue to use the configured Main Agent runtime.

## 2.10.8.3 - Project Workspace Overview Foundation

### Added
- Added a project-scoped Overview API that aggregates project identity, lifecycle state, task status counts, team membership, project conversations, execution runs, pending approvals, latest task plan, baseline milestones and recent activity from persisted records.
- Expanded the Project Workspace Overview with task status, resource, planning, attention and recent activity panels backed by the new API.

### Changed
- Kept the existing Project Workspace, Chat, Tasks, Team, Execution, Project Prompt and Knowledge interactions; this is an incremental integration, not a page rewrite.
- No database migration was required.

### Validation
- Added a backend regression test for the aggregate Overview response and its persisted task, lifecycle, execution and activity data.

## 2.10.8.2 - Deduplicate Persisted Streaming Assistant Messages

### Fixed
- Final Main Agent responses now update the durable partial Assistant message created by SSE checkpoints instead of appending a second Assistant message.
- Refresh the latest persisted stream checkpoint before finalization so the final write reuses its existing message ID and sequence, avoiding duplicate SQLite rows caused by independently loaded Chat snapshots.
- Mark the finalized message as non-streaming and preserve its original creation timestamp and message identity.
- Keep partial-output persistence for disconnect recovery; historical duplicate messages are not modified or deleted.

### Validation
- Added regression tests for replacing an existing stream checkpoint, finalizing when no checkpoint exists, and ensuring one request cannot overwrite another request's checkpoint.

### Notes
- This release changes only new Main Agent streaming message persistence. Existing Chat history is preserved.

## 2.10.8.1 - Enforce Runtime Context on Native Ollama Chat

### Fixed
- Replaced Ollama OpenAI-compatible `/v1/chat/completions` inference calls with the native `/api/chat` endpoint for Main Agent, rolling summaries, Team Planner, and Specialist Agent execution.
- Pass each model's persisted Runtime Profile as native `options.num_ctx` on every inference request; the OpenAI-compatible endpoint does not expose per-request context sizing.
- Normalize native Ollama streaming, tool-call and usage responses into the existing internal Chat response contract.
- Verify `/api/ps` after inference and reject the result when the live model is missing or its `context_length` differs from the configured target.
- Preserve native tool-call arguments as structured objects when replaying prior Assistant tool calls.

### Validation
- Added focused tests for native request payloads, context parameter precedence, tool-history conversion, streaming/tool-call normalization, usage mapping, and fail-closed behavior when the live context is 4096 but the configured target is 16384.

### Notes
- Runtime context is now set per request through Ollama's native `/api/chat` endpoint. The OpenAI-compatible `/v1/chat/completions` endpoint does not support setting context length per request; see the Ollama API documentation.
- This package has not been tested against the user's local Ollama runtime; local validation is still required.

## 2.10.8.0 - Centralized Structured JSON Logging

### Added
- Added a centralized Python Logging Manager with JSON Lines output and consistent UTC timestamps, logger/module/event fields, and execution context identifiers.
- Added configurable Application, Error, Model Runtime, and HTTP Access log channels with independent file routing.
- Added FULL, NORMAL, ERROR_ONLY, and DISABLED logging modes, optional LOG_LEVEL override, and launcher-level controls in START_LOCAL_AGENT.command.
- Added correlation/request context propagation for HTTP requests and Chat turns, including Chat, Project, Task, Agent, and execution identifiers where available.
- Added structured Main Agent Chat lifecycle and Specialist dispatch events; routed existing MODEL_RUNTIME events to the dedicated runtime logger.
- Added credential-pattern redaction, size-based log rotation, bounded backup retention, and critical-only stderr fallback when file logging is disabled.
- Added an ASGI request middleware that returns X-Request-ID and X-Correlation-ID response headers and records completed HTTP requests as JSONL.

### Changed
- Backend startup now uses `python -m backend.run` so logging is configured before importing the FastAPI application.
- Uvicorn access logging is replaced by correlation-aware structured access events; Uvicorn error logs use the centralized application handlers.
- Backend launcher stderr diagnostics are stored separately from structured JSONL application logs.

### Validation
- Added tests for JSONL schema/routing, logging modes, level override, runtime-channel control, redaction, rotation, context propagation, and HTTP access context.

### Notes
- LOG_LEVEL is optional; when blank, LOG_MODE determines the threshold (FULL=DEBUG, NORMAL=INFO, ERROR_ONLY=ERROR).
- DISABLED disables file logging but retains CRITICAL stderr diagnostics.
- File handlers use synchronous rotating writes in this release to keep lifecycle and shutdown behavior simple; asynchronous queue-based logging remains a future performance option pending profiling.

## 2.10.7.1 - Task-Scoped Model Unloading and Main Agent Resume

- Added explicit Ollama model unload after a normal Main Agent Chat turn completes.
- Release the Main Agent model while it awaits a synchronous Specialist dispatch; the next reasoning iteration reloads it through the saved Runtime Profile.
- Release the Specialist model after its dispatch completes.
- Unload operations are serialized with model reload operations and verified through Ollama `/api/ps`.
- Agent task execution remains in the active Main Agent turn while its model is unloaded; this is an in-request pause/resume, not a durable background workflow scheduler.

# Changelog

## 2.10.7.0 - Unified Per-Model Ollama Runtime Loading

### Fixed
- Strengthened Ollama model reload: explicitly sends an empty prompt with the selected model's persisted `options.num_ctx` and `keep_alive`.
- Waits for the prior runner to disappear from `/api/ps` before preloading, then polls runtime status and verifies the actual context.
- Retries a context mismatch once with a clean unload/reload; refuses model execution if the requested context is still not active.
- Added structured `[MODEL_RUNTIME]` logs for target context, preload options, unload, and actual-context verification.
- Routed Specialist Agent execution and Team Planner calls through the same per-model runtime verification used by Main Agent.
- Routed rolling conversation-summary model calls through the selected model's Runtime Profile.

### Changed
- Runtime configuration is now enforced at every identified Ollama chat-completion entry point rather than only the primary Main Agent chat path.
- Bumped application version to 2.10.7.0.



## 2.10.6.0 - Per-Model Runtime Configuration UI

### Added
- Installed Models entries are now interactive and open a model-specific Model & Context dialog.
- Runtime profiles are loaded and saved by the selected Ollama model name; newly discovered models receive their own default profile on first configuration access.
- The dialog exposes Target Runtime Context, Application Token Budget, Output Token Reserve, warning/recovery thresholds, Keep Alive, and read-only runtime status.
- Runtime status now compares the saved target context with Ollama `/api/ps` and explicitly reports `context_mismatch` when the loaded model uses a different context.

### Changed
- Removed the fixed Main Agent-only Model & Context panel from Settings. Agent-to-model assignment remains in Agent Management.
- Installed model discovery remains dynamic; refreshing the model list does not hard-code model names or change Agent assignments.

### Notes
- Keep Alive remains the Ollama idle-unload policy. This release does not introduce a separate cross-Agent runtime reference counter or immediate unload-on-last-task lifecycle manager.
- Runtime profiles for models no longer installed are retained in the local configuration file; they are not silently deleted.

## 2.10.5.1 - Runtime Configuration Lifecycle Fix

### Fixed
- Model cold-start and reload now re-read the latest persisted per-model runtime configuration after acquiring the reload lock.
- Ollama startup is verified against `/api/ps`; inference is blocked if the model did not load or the actual context window does not match the configured `num_ctx`.
- Prevented silent continuation with an incorrectly configured runtime after a failed or mismatched preload.
- Preserved Ollama Keep Alive behaviour; idle model shutdown remains managed by Ollama, and the next request reloads the latest saved configuration.


## 2.10.5.0 - Reliable Chat Turn Recovery and Lightweight Global Chat

### Fixed
- Added a durable Chat turn-status endpoint backed by `sys_chat_turn_requests`, allowing the frontend to recover the final persisted Chat state after an SSE connection closes before the `done` event arrives.
- Global Chat and Project Chat now poll the turn-status endpoint after an unexpected SSE EOF instead of immediately marking an accepted turn as failed.
- Distinguished transport interruption from backend turn completion; a disconnected browser no longer implies that the underlying turn failed.
- Reduced Global Chat prompt assembly by excluding Project settings, Project catalogs, and the full Specialist Agent catalog when the Chat is not bound to a formal Project.
- Kept Project-specific prompt resources available in Project Chat.

### Notes
- SSE remains the live transport. SQLite-backed turn status is the recovery source of truth; this release does not yet implement full per-event replay or WebSocket transport.
- HTTP errors such as context-budget 413 remain explicit backend errors and are not retried as network interruptions.

### Validation
- Backend regression tests cover streamed output framing and terminal completion events.
- Frontend production build requires installing the declared npm dependencies in the user's local environment.


## 2.10.4.0 - MainAgent Routing, Attachment Context and SSE Reliability

### Fixed
- Corrected Server-Sent Events framing to emit real newline-delimited SSE records; the previous escaped separators could cause the browser stream parser to wait until the connection closed and report an incomplete response.
- Unified Global Chat and Project Chat on the same SSE consumer and flush the UTF-8 decoder tail before checking for the terminal event.
- Preserve the terminal SSE event when the backend task completes around a keep-alive timeout.
- Reuse a prior Chat attachment when a later user message explicitly refers to that file, provided the stored attachment still exists and remains an eligible text/CSV resource.
- Prevent generic attached-file questions from activating Project Root / Workspace filesystem operations.
- Stop activating Workspace output tools merely because an attached filename contains a CSV/XLSX extension.
- Return null for an existing Project that has no Team Plan; when opening such a Project, the UI asks the Team Planning endpoint to generate a draft rather than treating the expected state as an API error.

### Behaviour
- Temporary file inspection and basic data analysis remain Chat-scoped and do not create a Proposal or Project.
- Explicit Project/source-code directory operations continue to use the Project/Workspace tool path.
- Team Plan generation creates a draft; existing approval rules remain in force.

### Tests
- Added regression coverage for SSE event framing, attachment reuse across turns, non-file follow-up isolation, temporary-vs-project file routing, and the no-Team-Plan lifecycle state.

## 2.10.2.3 - Attachment Send and Download Fix

- Clear staged Global Chat attachments immediately when a message is submitted, rather than waiting for Main Agent inference to finish.
- Restore staged attachments if message submission fails.
- Render submitted attachment references as clickable download links in the corresponding user message.
- Added a safe download endpoint restricted to files under `chat_attachments`.

## 2.10.2.2 - Chat Context and Attachment UX

- Removed the Project context selector from the Chat top bar. Chat context is managed through the Chat list's move-to-Project / move-to-Global actions.
- Moved Global Chat attachment chips into the composer; pressing Enter or Send with attachments and no typed text submits an attachment message with the default request “请分析附件”.
- Added attachment upload and context-file selection to the Project Chat composer, using the dedicated Chat attachment endpoint and passing eligible attachment paths as `context_files` when sending a message.
- Kept Project Chat attachment selections isolated per selected Chat and cleared them when switching to another Project Chat.\n- Rendered submitted Global Chat attachment names inside the corresponding user message bubble; staged attachments are cleared from the composer after successful submission.
- Kept Workspace uploads and existing Project resource-binding flows unchanged.

## 2.10.2.1 - Chat Attachment Upload Repair

- Added a dedicated `POST /api/chats/{chat_id}/attachments` endpoint for Chat attachments, separate from Workspace uploads.
- Chat attachments are stored in `AgentWorkspace/chat_attachments`, registered in the Global Resource Registry, and returned as workspace-relative context references.
- The Chat composer now uses its own file input and upload handler; eligible text/CSV/JSON/YAML/TOML files are added to the current Chat context after successful upload (according to the backend text-context allowlist).
- Upload errors are reported per file. Network failures now identify the LocalAgent API endpoint and suggest checking the backend service.
- Workspace upload behavior remains unchanged.

[2.10.2] - 2026-12-03

### Added
- Added a Global Resource Registry for reusable files and datasets, independent of Project ownership.
- Added resource version records, Project Resource Requirements, Project Resource Bindings, Task Resource Bindings, and resource access grants (database migration v014).
- Registered uploaded files as global resources and inspected CSV/JSON headers and row counts; unsupported formats remain visible but are not marked data-ready.
- Added APIs to list global resources, define Project data requirements, bind resources to Projects and Tasks, and inspect Project Data Readiness.
- Added P4 Data Requirements & Usage Policy guidance, including dynamic rolling-window rules such as the latest 24 months without hardcoded dates.
- Passed Task-bound resource metadata, schema, selection filters, and access readiness into Specialist execution context.
- Added upload feedback distinguishing receipt, inspection, unsupported formats, and registration failures.

### Notes
- The initial registry inspection supports CSV and JSON tabular data. XLSX and other formats are registered as unsupported for structured data inspection until a corresponding reader is implemented.
- Project-level data policy is documented in P4; task-specific resolved filters must be provided through Task Resource Binding. Automatic inference of date columns and fully automatic execution-time date-window resolution remain follow-up work.

## [2.10.1.1] - 2026-12-02

### Fixed
- Prevented oversized rolling conversation summaries from consuming the entire Main Agent input budget.
- Bounded saved summaries dynamically and reserved context capacity for the current request and recent conversation history.
- Improved context overflow diagnostics to distinguish an oversized System Prompt from an oversized saved summary.

## [2.10.1] - 2026-12-02

### Added
- Added persistent Project Workflow Runs, ordered workflow steps, and append-only workflow events.
- Added idempotent start-or-resume workflow API and workflow status/pause endpoints.
- Added Main Agent tool `start_or_resume_project_execution` for explicit start/continue instructions in a Project-bound Chat.
- Linked workflow runs to the existing governed Project Execution Run and Specialist review lifecycle.

### Changed
- Repeated start/continue requests reuse the active workflow instead of creating a duplicate workflow run.
- Main Agent instructions now require the real workflow tool result as evidence; emitting tool JSON alone is not execution.

### Notes
- Specialist execution still follows the existing synchronous dispatch path in this release; durable background workers, heartbeats, checkpointed long-running tool execution, and multi-worker concurrency remain future work.

# Changelog

## [2.10.0] - 2026-12-02

- Added durable project execution runs and Specialist execution result/review records (database migration v012).
- Added Main Agent orchestration APIs for execution overview, project execution start, dependency-aware ready-task discovery, and deterministic Specialist assignment based on declared capabilities and tools.
- Added serial project-task dispatch through the existing Agent Dispatcher and Specialist Runtime, with execution attempts, result persistence, error capture, and Agent status restoration.
- Added result review actions to accept, request revision, or reject Specialist output; accepted tasks unlock dependent tasks and contribute to project progress.
- Added one-step execution advancement and startup recovery for interrupted attempts, including retry-limit handling and Specialist availability restoration.
- Added project execution activity-log events. A formal Project Approval followed by the explicit Start command records the one-time Product Owner execution authorisation; an active Project Prompt (P4) remains a mandatory server-side gate.
- Changed Start Project Execution into an orchestration action: it now automatically assigns eligible Specialists and dispatches the first dependency-ready task, rather than only creating an execution-run record. The UI no longer requires a separate Auto-assign or Run Next Task click to begin.
- Kept the execution model local-first, single-model, and serial; no background worker or multi-agent concurrency is introduced in this release.

## [2.9.5.10] - 2026-12-01

- Replaced the always-visible Project Prompt document editor with a compact version history list.
- Added a version detail dialog that loads a selected immutable version for viewing and editing; saving creates a new pending candidate rather than overwriting history.
- Added explicit guidance that Agents use the Active P4 version; pending candidates do not replace it until Product Owner activation.
- Preserved the initial pending baseline behavior when no P4 version has yet been activated, with draft status disclosed to Agents.


## [2.9.5.9] - 2026-12-01

- Moved the Project name into the application breadcrumb: Local Agent / Projects / Project Name; made Projects navigate back to the project directory and moved the project lifecycle status into the top bar.
- Removed the oversized Project Details title block to reclaim vertical space.
- Hid Project Context Overview from Tasks and Team tabs while retaining it on Overview, Project Prompt, and Knowledge; Workspace continues to show only the selected Chat's request context.
- Added a read-only Task Plan version detail endpoint and clickable version history UI showing each saved task/dependency snapshot.
- Historical plan snapshots are explicitly read-only and do not modify the current task list.


## [2.9.5.8] - 2026-12-01

- Refined Project Details layout with a compact tab header that connects directly to each tab's content, removing the unused vertical gap on non-Chat tabs.
- Limited request-specific Chat Context controls to the Project Workspace (Chat List) tab.
- Added a Project-level Context Overview to non-Chat tabs, separating P4 Project Prompt and P5 Project Knowledge estimates and status from per-Chat request budgets.
- Improved responsive spacing, section hierarchy, typography, and Project Prompt editor/action-footer layout.


## [2.9.5.6] - 2026-12-01

- Hardened Task Plan persistence for local models that omit optional task fields: task_key is accepted as the task name and missing completion criteria receive a safe default before any database write.
- Made full Task Plan writes incremental and idempotent: existing same-name project tasks are reused, only new tasks are inserted, and existing dependencies are not duplicated.
- Propagated handler-level `success: false` through the ToolManager result envelope so failed persistence is reported as a failed tool call rather than a successful invocation.
- Clarified Main Agent routing: a single-task addition must use `create_project_task`; full task-plan submission must inspect and reuse existing tasks.

# Changelog

## [2.9.5.5] - 2026-12-01

- Unified Chat Project binding persistence with the Project business-context record and revalidated the binding from SQLite before registering project-scoped Agent tools.
- Chat header Project selection now refreshes the Project directory, verifies the server-persisted Project ID, and reloads the active Chat from the server.
- Clearing a Chat Project binding also clears its Project business-context association.


## [2.9.5.4] - 2026-12-01

- Added a Project context selector to the global Chat header so users can explicitly bind or unbind the current Chat to a formal Project; binding is persisted through the existing Chat update API.
- Added safe auto-binding for references such as “this project” only when exactly one formal Project exists; ambiguous references remain unbound rather than guessing.
- Changed single-task creation to derive the Project ID from the trusted current Chat binding, so incremental additions (such as a Testing Phase) preserve existing tasks and cannot use model-invented Project IDs.
- Kept full task-plan creation for initial or replacement decompositions and instructed task content to follow the language of the user's request.


## [2.9.5.2] - 2026-12-01

- Added a Project-bound batch Task Plan creation tool that persists multiple tasks, parent-child relationships, dependencies, a versioned plan snapshot, and approval/change-log records atomically.
- Routed existing-Project task decomposition and confirmation requests to Task Planning instead of Proposal creation; the backend derives the Project ID from the trusted current Chat binding and rejects unbound Chats rather than accepting placeholders such as `P4`.
- Bound Project Task listing to the current Chat's Project, preventing the model from inventing a Project ID while inspecting existing tasks.
- Added dependency-cycle validation and regression tests for batch task creation, persistence, approval state, and routing.


## [2.9.5.1] - 2026-12-01

- Enforced server-side Chat history access scopes for recent-chat listing, message search, and exact transcript retrieval: Global Chats can access only other Global Chats; Project Chats can access only other Chats in the same Project.
- Applied Project/Global scope filters in cross-Chat retrieval queries before result limits, preventing unrelated records from crowding retrieval results.
- Separated retrieved cross-Chat material from base System Context in context accounting and exposed Current Chat Context and Retrieved Context as separate rows in both Context panels.
- Added an automatic forced-compaction and reassembly retry after context assembly exceeds budget; original messages remain persisted and no silent truncation is performed.


## [2.9.5] - 2026-12-01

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

## [2.9.4.3] - 2026-12-01

### Changed
- Added Project Chat context usage and context-management controls, including token estimates, context breakdown, and conversation compaction.
- Synchronized Project Chat creation and list-level changes with the global Chat workspace without requiring a browser refresh.
- Reworked the Project detail layout to use the available viewport, reduce unused top spacing, and keep the conversation composer visible at the bottom of the workspace.
- Removed the duplicate New Chat action from the Project Workspace heading; New Chat remains available in the Project Chat List.

## [2.9.4.2] - 2026-12-01

### Changed
- Simplified the Project Workspace Chat List to show only Chats associated with the current Project, without repeating category or Project directory levels.
- Moved `New Chat` to the Project Chat List header; new conversations are created directly with the current `project_id` and opened automatically.
- Removed the duplicate `New Chat` action from the empty conversation pane.

## [2.9.4.1] - 2026-12-01

### Changed
- Standardized Project Chat navigation controls and compacted the Project Workspace layout so the conversation composer remains visible within the initial viewport.
- Added consistent dismissal behavior for create and overflow menus.
- Set `Temp` as the default category for Chats unlinked from a formal Project.

## [2.9.4] - 2026-12-01

### Added
- Added a fixed, non-editable `Project` system category for Chats associated with formal Projects.
- Added Chat-to-Project assignment, reassignment and unlink actions from the Chat & Inquiry overflow menu.
- Added Project Chat creation shortcuts from the Chat & Inquiry create menu.
- Ensured Project-associated Chats appear under the corresponding Project in Chat & Inquiry and in that Project's Workspace Chat List.
- Added explicit New Chat and New Category actions to the Chat & Inquiry create menu.
- Standardized typography across category, Project and Chat rows.

### Changed
- Kept Work and user-defined categories separate from the fixed Project category; user-defined categories remain renameable and deletable.
- Made `project_id` the source of truth for Project association; linked Chats are grouped under Project regardless of their former category.

## [2.9.3.1] - 2026-12-01

### Added
- Added three-level Chat navigation: conversation category → associated Project → individual Chat.
- Added collapsible category and Project branches while retaining non-Project conversations under their conversation category.
- Made the full Project Chat row selectable and moved Pin, Rename and Delete into a compact overflow menu.
- Made full Chat rows selectable in Chat & Inquiry and consolidated row actions into an overflow menu.

## [2.9.3] - 2026-12-01

### Fixed
- Fixed an extra closing parenthesis in the embedded Project Chat message-list JSX conditional that prevented Vite from parsing `frontend/src/App.jsx` and loading the application.

### Verification
- JSX parser / Vite production build: pending environment validation.
- Backend source and regression tests: unchanged from V2.9.2; corrective change is limited to JSX syntax and release metadata.

## [2.9.2] - 2026-12-01

### Fixed
- Restored and explicitly styled the Chat & Inquiry category hierarchy, keeping category selection separate from the recent conversation list.
- Reduced Project Details header typography, vertical spacing and workspace-panel padding so the five Project tabs and workspace content move higher on the page.
- Reworked Project Chat selection to load only the selected conversation from a project-scoped endpoint instead of fetching every Chat and transcript on each click.
- Added request sequencing and immediate selected/loading feedback so rapid Chat switches cannot display stale transcripts or appear unresponsive.
- Persisted the last-opened Project Chat asynchronously after the selected transcript is rendered.

### Added
- Added `GET /v1/projects/{project_id}/chats/{chat_id}` to retrieve one Project-owned Chat and its ordered messages without scanning unrelated conversations.

### Compatibility
- No database schema changes or migrations.
- Existing Chat records, categories, messages, project associations and local configuration are retained.
- Main Agent routing, Specialist dispatch, Tool permissions and Chat Runtime are unchanged.

### Verification
- Python source compilation: passed (79 files).
- Project Workspace and Chat Management regression tests: 7 passed.
- Frontend production build: not run because frontend dependencies are not installed in this environment.

## [2.9.1] - 2026-12-01

### Added
- Added an embedded Project Chat window inside the Project Workspace. Selecting a Chat loads its persisted transcript without navigating to the standalone Chat & Inquiry page.
- Added in-workspace message composition and continued Main Agent conversations through the existing `/chats/{chat_id}/messages` endpoint, retaining request idempotency.
- Restored the last-opened Project Chat when opening a Project and persisted subsequent Chat selection through the existing project workspace-state endpoint.
- Kept independent Chat histories and the existing New, Rename, Pin and Delete lifecycle actions available in the Project Chat List.
- Added responsive two-pane Project Chat layout, with a stacked layout on narrow screens.

### Changed
- Completed the five Project tabs: Workspace, Overview, Tasks, Team and Project Prompt. Existing Project Overview, Task, Team Plan and Prompt content now renders in its corresponding tab rather than below the Workspace panel.
- Removed the duplicate `Open Project Chat` action and redundant `Chats` heading/description from Project details.
- Preserved proposal confirmation actions and generated-artifact links in the embedded conversation view.
- Updated frontend package version and README documentation to 2.9.1.

### Compatibility
- No database schema changes or migrations.
- Reuses the existing Chat, Message, Project workspace-state and Chat action APIs; existing records and local configuration are retained.
- No changes to Main Agent routing, Specialist dispatch, Tool permissions or Chat Runtime.

### Verification
- Python backend source compilation: passed.
- Frontend JSX transpilation/syntax diagnostics: 0.
- Frontend production build: not run; npm dependency installation timed out in this environment. JSX transpilation/syntax validation completed separately with zero diagnostics.
- Backend regression suite: 133 passed, 4 parameterized subtests passed.

## [2.9.0] - 2026-12-01

### Added
- Introduced the Project-centric Workspace foundation in the Projects area.
- Added project Chat listing with per-Chat message counts and last-opened Chat restoration.
- Added a persisted project workspace-state record for last-opened Chat and a new additive SQLite migration (V009).
- Added Project Dashboard task, completed-task, team, and Chat count metrics.
- Added Project Workspace navigation tabs as the foundation for subsequent V2.9 increments.
- Added project-scoped Chat pin, rename, and delete actions; pinned Chats sort first.

### Changed
- Opening a Project now restores its last-opened Chat, falling back to the most recently updated Project Chat.
- Creating a new Project Chat remains explicit; opening a Project no longer creates a duplicate empty Chat when one already exists.

### Notes
- Overview, Tasks, Team, and Project Prompt remain backed by the existing Project detail sections; their full tab relocation is not part of this increment.
- Rich in-workspace message rendering and full tab relocation remain planned for later V2.9 increments.
- Existing databases are upgraded additively. No existing Chat or Message history is deleted.


## 2.8.8 - 2026-12-01

### Documentation
- Aligned the README files and architecture documentation with the V2.8.8 implementation.
- Documented the actual P0 → P0.5 → P1 → P2 → P3 → P4 → P5 → optional P6 prompt assembly order.
- Clarified implemented versus schema-only Memory capabilities, conditional keyword-based cross-Chat retrieval, rolling-summary/compaction behaviour and per-model token-budget settings.
- Explicitly documented that a standalone Context Recovery Controller and durable restart-safe Specialist queue are not implemented.

### Fixed
- Fixed Chinese project-initiation phrases such as “做一个项目” and “先做下项目分析工作” failing to activate Proposal planning tools.
- Prevented generic business-project analysis wording from exposing project repository file tools; those tools now require a concrete file, directory, code or application reference.
- Disabled Specialist dispatch-tool exposure during Proposal/initiation planning so Main Agent must prepare the Proposal before any Specialist execution can begin.
- Kept explicit repository/file inspection and direct Project-table creation routes separate from Proposal planning.

### Tests
- Added regression tests for Chinese project-initiation phrasing, project analysis requests, repository/file routing and direct Project-table writes.
- Full backend suite: 132 passed, 4 parameterized subtests passed.

## 2.8.7 - 2026-12-01

### Added
- Introduced per-turn Work Mode classification: Chat, Project and Temporary Task. Modes can change inside one Chat; an existing Project binding alone does not force Project governance.
- Added bounded P5 context fields for the selected Work Mode, current host-local timestamp/time zone and Task identifier.
- Serialized Specialist model execution globally across AgentDispatcher instances with a concurrency limit of one; returned dispatch metadata identifies queued calls and the enforced limit.
- Added Main Agent governance instructions distinguishing temporary work from formal Project lifecycle work and separating queueing, execution, review and completion.
- Added V2.8.7 architecture documentation for Work Modes, Project lifecycle, sequential execution and context/memory boundaries.

### Tests
- Added routing tests for ordinary chat, Chinese project initiation, temporary database/file tasks, Project-bound ordinary questions and project management.
- Added a concurrency regression test proving two Dispatcher instances cannot execute Specialist calls simultaneously.

### Notes
- The sequential execution lock is process-local. A durable, restart-safe task queue with persisted execution states remains a subsequent implementation step.
- This release does not yet claim full automatic memory consolidation or a durable end-to-end Project execution queue.

## 2.8.6 - 2026-11-30

### Fixed
- Fixed Ollama OpenAI-compatible chat requests failing with HTTP 400 when prior assistant tool calls contained `function.arguments` as an object instead of a JSON string.
- Added request-boundary serialization for tool-call arguments while retaining structured arguments in internal execution and persisted chat history.
- Preserved already-serialized argument strings and correctly encoded empty, Unicode, quoted, newline and backslash-containing values.
- Applied serialization to the complete outbound message history, covering restored conversations, compaction/reconstruction and tool-result continuation without mutating stored messages.

### Tests
- Added regression coverage for structured and string arguments, empty arguments, Unicode and escaping, multiple tool calls, history immutability and tool-result continuation.

## 2.8.5.1 - 2026-11-30

### Fixed
- Fixed Context Monitor initial estimated usage showing zero when the last context report model identifier did not exactly match the currently selected Main Agent model.
- Unified the headline estimate, usage percentage, progress bar and remaining-token calculation around the same request estimate.
- When a matching report is unavailable, derive the initial estimate from the displayed System, Project and Dynamic Context category totals; retain draft input as an additional estimate.
- Kept actual input/output token statistics separate from estimated usage.

## 2.8.5 - 2026-11-30

- Added persistent per-model Ollama runtime configuration in the local agent state directory.
- Added Target Runtime Context (`num_ctx`), Application Budget, Output Reserve, warning/recovery thresholds, and keep-alive settings per model.
- Added model reload/apply flow with `/api/ps` runtime verification and explicit pending/failure states.
- Main Agent model selection now drives the runtime configuration used by chat requests and Context Monitor.
- Context Monitor initializes from persisted Main Agent model configuration without waiting for an Ollama request.
- Reordered Settings sections: Installed Models appears before Model & Context.
- Corrected input-budget accounting so Application Budget is the input allowance and Output Reserve is additional headroom.

## [2.8.4] - 2026-11-30

### Changed
- Reduced fixed prompt overhead across P0, P1 and Main Agent P2 while retaining safety, governance, project lifecycle, delegation and conversation-continuity requirements.
- Compressed P5 session metadata into a compact single-line representation; kept P6 current user instructions verbatim.
- Reduced P0.5 runtime context to invocation-relevant facts, omitting database table listings and the non-callable capability catalog from every model request. Full runtime snapshot remains available internally.
- Preserved P4 project instructions without truncation because they contain project-specific authoritative requirements.

### Tests
- Added prompt-size and runtime-context compaction regression assertions.
- Backend test suite: 108 passed.

## [2.8.3] - 2026-11-30

- Add durable Chat turn request IDs and idempotent replay for completed requests.
- Serialize message execution per Chat within the backend process to prevent overlapping turns from interleaving.
- Persist request lifecycle status and response snapshots in schema V8 without modifying existing Chat messages.
- Generate a unique request ID in the frontend for each new user submission; identical text with a new ID remains a new turn.
- Strengthen Main Agent instructions to prioritize the active User Turn, resolve conversational references against ordered history, and avoid repeating a prior answer when asked what the user previously asked.
- Add regression coverage for duplicate requests, in-progress retries, and concurrent same-Chat submissions.

## [2.8.2] - 2026-11-30

- Make manual chat compaction repeatable and idempotent; report already-minimized and no-savings outcomes without server errors.
- Keep the prior summary when a candidate compaction does not reduce estimated tokens.
- Standardize the Context panel and compaction feedback in English, including the action label “Compact to Minimum”.

## [2.8.1] - 2026-11-30

- Distinguish Ollama model context metadata from the currently loaded runtime context window using `/api/ps`.
- Enforce the detected runtime context window as the request budget ceiling when available.
- Add a three-group Context breakdown: System, Project, and Dynamic.

# Changelog

## [2.8.0] - 2026-11-30

### Added
- Expanded Context panel with manual current-chat compaction and before/after token estimates.
- Schema V7 tables for per-request token usage, chat compaction history, memory versions, and consolidation job tracking.
- Persisted per-request token statistics when the compatible Ollama endpoint returns usage fields; otherwise records an explicitly marked estimate.

### Changed
- Added a manual chat compaction endpoint that updates the rolling summary while preserving original chat messages.
- Exposed estimated input token count and configured context budget in the Context panel.

### Notes
- Runtime context-window discovery/configuration and fully on-demand scoped memory retrieval remain incomplete and require further implementation/validation.

## 2.7.4 — Explicit SQL Execution & Proposal Follow-up Routing

- Execute a single explicitly supplied read-only SQL statement deterministically through `sqlite_query` before model synthesis; include the actual result rows in current-turn evidence and record the query in execution evidence.
- Preserve the SQLite authorizer as the enforcement boundary; explicit SQL parsing accepts read-oriented statement forms only and executes one complete statement.
- Detect structured user replies to a preceding Assistant request for Proposal details and expose `prepare_project_proposal` on that follow-up turn.
- Add prompt guidance so Main Agent treats supplied project name, scope, deliverables and timeline as fulfilment of its prior request, saves a Proposal discussion draft, and does not falsely claim that proposal tools are unavailable.
- Add regression tests for explicit SQL execution, query extraction, and conversational Proposal-detail follow-ups.

### Documentation and repository packaging

- Updated the English and Chinese README files to describe the V2.7.4 product capabilities, architecture, technology stack, setup and data-handling boundaries; version-by-version changes remain in this changelog.
- Added a dedicated V2.7.4 release note and a release-notes index under `docs/releases/`.
- Included the repository's Apache-2.0 licence in the source package.
- Retained installation, configuration, troubleshooting, architecture, contribution, security, code-of-conduct and roadmap documentation.
- Kept local runtime state, installed dependency directories, databases, logs and user workspace data out of the distributable source archive.

## 2.7.3 — Unified Execution & Temporary Specialist Delegation

- Made Main Agent's execution model independent of Project Governance: requests can be answered directly, executed with registered Tools, or delegated as temporary Specialist work.
- Exposed read-only SQLite query plus `list_recent_chats`, `search_chat_history` and `get_chat_history` tools to Main Agent by default; database modification remains request-scoped and is not enabled for ordinary queries.
- Kept Specialist delegation available alongside database, Project, Proposal and other tool modes instead of suppressing delegation when a tool-oriented intent is detected.
- Separated temporary delegation from formal Project Task dispatch. Temporary work does not require a Project, Proposal, Active Project Prompt or Project execution authorisation and cannot carry a formal task ID.
- Retained governance checks for Project-scoped dispatch: it must reference an existing task in a linked Project and the Project must be execution-authorised.
- Persisted temporary and Project-scoped Specialist dispatch evidence in `sys_execution_evidence` and returned the execution scope with the dispatch result.
- Fixed Specialist Runtime's effective-tool permission reference so the runtime environment can be assembled correctly during actual Agent execution.
- Added regression coverage for Chat history tools, direct-vs-delegated routing, temporary delegation scope and Specialist runtime setup.

## 2.7.2 — Conversation Context Continuity & Memory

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

## 2.7.1 — Main Agent Project Creation Routing

- Added an explicit Main Agent `create_project` management Tool that writes directly to `sys_projects` when the Product Owner requests direct formal Project creation.
- Added read-only `list_project_proposals` Tool support, distinct from the formal Project catalogue.
- Expanded English and Chinese project-management intent detection, including direct Project-table write requests.
- Separated Project creation routing from Proposal drafting and Temporary Workspace creation; project creation alone no longer exposes or triggers Temporary Workspace tools.
- Bound a successfully created Project to the current Chat and persisted execution evidence.
- Kept direct Project creation separate from execution authorisation: no tasks, Agent assignments or execution permissions are created.
- Made Project Prompt initialisation a reported secondary result so a committed Project row is not misreported as a failed database write.
- Added focused routing and database-write regression tests.

## 2.7.0 — Agent Database File Import

- Added a Main Agent tool to import uploaded CSV and JSON files into the application's SQLite database.
- Added migration `v005` and the `sys_data_imports` registry for imported dataset metadata.
- Imported data is written to isolated `user_data_*` tables; system tables are never direct import targets.
- Added guarded `create`, `append`, and `replace` modes. Append requires a matching schema; replace is limited to importer-managed tables.
- Added workspace path validation, file-size/row limits, transactional writes, type inference and identifier preservation.
- Added focused tests for CSV/JSON imports, append/replace, path traversal, table namespacing and leading-zero identifiers.
- Project association, XLSX parsing, preview/mapping UI and data versioning remain out of scope for this release.

## 2.6.1 — Agent Capability & Tool Permission Separation

- Separated Agent Capability assignments from direct Tool assignments in Agent Management.
- Added a capability-to-tool grant catalog for implemented Specialist capabilities.
- Added effective permission resolution: inherited capability tools plus direct tools, minus explicit denials.
- Applied resolved permissions to Specialist Runtime tool registration.
- Added explicit Deny support for registered API tools and system tools.
- Kept legacy free-text capability labels as descriptive-only notes; they do not grant execution permissions.
- Updated the Capabilities page to show assignability, risk level and granted tools.
- Added regression tests for permission inheritance, direct grants, deny precedence and runtime enforcement.

## 2.6.0 — Unified Context, Workspace & Artifact Management

- Added persisted per-Chat Business Context and APIs to bind Proposal/Project/task context.
- Main Agent receives persisted Business Context from SQLite as runtime context.
- Added Temporary, Project and Global Workspace records and managed directory creation.
- Added Artifact Registry with file checks, SHA-256 checksums, workspace path-containment validation and status transitions.
- Added execution evidence records for context binding and artifact registration.
- Added SQLite schema migration v004; previous migrations remain immutable.

See `docs/releases/` for historical implementation notes. Historical notes may describe intermediate states and are not a substitute for checking current source code.

## V2.8.0 — Context Settings & Monitor Refinement

- Keep the Settings navigation control visible while Agents, Tools, and Capabilities content scrolls.
- Add Settings → Model & Context with persistent application token budget, output reserve, warning/recovery thresholds, and Ollama model context metadata lookup via `/api/show`.
- Apply saved application budget and output reserve to subsequent chat requests.
- Replace the context detail count-only emphasis with a progress bar showing the last request estimate plus a live estimate for unsent composer text.
- Rename the manual context action to the compact, typography-matched “压缩” button.
- Keep original chat messages; after compaction, subsequent requests use the updated summary and recalculate their own context estimate.
- Clarify that model metadata context length is not necessarily the active Ollama runtime `num_ctx` window; when Ollama does not expose a limit, the UI does not invent one.

## [2.11.1.2] - 2026-12-06
### Fixed
- Preserve new-project initiation intent across clarification turns, even when the user's follow-up omits the word "project".
- Prevent substantive Specialist dispatch during Pre-Initiation; reject forged or stale dispatch attempts at runtime with a governance-stage explanation.
- Clarify the mandatory project lifecycle stages, readiness gates, single package approval, separate execution authorisation, task readiness validation, progress reporting and change control in the Main Agent role prompt.
- Add routing regression tests for multi-turn project initiation continuity.

## [2.13.1.2] - 2026-12-10

### Fixed
- Context-aware standalone affirmative approval: short replies such as “yes” are treated as formal approval only when the immediately preceding Assistant message explicitly requested Proposal/Initiation approval.
- Main Agent mutation claims now require actual backend tool/service success or verified persisted evidence; prose SQL and placeholder IDs are explicitly non-evidence.

### Added
- Safe test-data reset command that creates a consistent SQLite backup and clears business/test records while preserving Agent and Tool configuration.

## [2.15.0.1] - 2026-12-11

### Fixed
- Added built-in capability and task-type defaults for the standard Specialist team so clean installations expose the tools required by each role without manual permission setup.
- Split Excel workbook creation and inspection registration so read-only QA Agents cannot create or overwrite workbooks.
- Expanded Data Analyst, Excel Specialist and QA Agent role instructions with explicit tool-use, evidence and completion-report requirements.

### Added
- Added a 20-row sample sales dataset, acceptance criteria and expected category summary.
- Added deterministic registered-tool-chain and project-worker end-to-end regression tests. These validate backend orchestration and local file tools without claiming live Ollama inference.
