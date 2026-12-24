import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { formatLocalTime } from "./timeFormat.js";
import { tx } from "./i18n.js";

// Prompt Management: system / role / process prompts (project prompts stay on the
// project page), saved Playbooks and the per-step model settings.

const LEVEL_ORDER = ["system", "role", "process"];
const STEP_LABELS = () => ({
  main_planning: tx("Main Agent 任务规划", "Main Agent planning"),
  main_recovery: tx("Main Agent 自动修复", "Main Agent recovery"),
  specialist_first: tx("Specialist 每次执行的第一轮", "Specialist, first round of each run"),
  specialist_after_error: tx("Specialist 工具出错后的下一轮", "Specialist, round after a tool error"),
  specialist: tx("Specialist 其他轮次", "Specialist, other rounds"),
  qa_inspect: tx("QA 检查文件", "QA inspecting files"),
  qa_verdict: tx("QA 下结论", "QA verdict")
});

function DiffView({ text }) {
  if (!text) return <div className="settings-info">{tx("没有差异。", "No differences.")}</div>;
  return <pre className="prompt-diff">{text.split("\n").map((line, index) => (
    <div key={index} className={line.startsWith("+") && !line.startsWith("+++") ? "diff-add" : line.startsWith("-") && !line.startsWith("---") ? "diff-del" : line.startsWith("@@") ? "diff-hunk" : ""}>{line || " "}</div>
  ))}</pre>;
}

function PromptEditor({ request, promptId, onChanged }) {
  const [detail, setDetail] = useState(null);
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  const [check, setCheck] = useState(null);
  const [diff, setDiff] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    setError(""); setCheck(null); setDiff(null);
    try {
      const data = await request(`/v1/prompts/${encodeURIComponent(promptId)}`);
      setDetail(data); setDraft(data.effective || ""); setNote("");
    } catch (err) { setError(err.message); }
  }, [promptId, request]);
  useEffect(() => { load(); }, [load]);

  async function run(action, message) {
    setBusy(true); setError(""); setNotice("");
    try { await action(); await load(); onChanged?.(); if (message) setNotice(message); }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  const post = (path, body) => request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

  async function validate() {
    setError("");
    try { setCheck(await post(`/v1/prompts/${encodeURIComponent(promptId)}/validate`, { content: draft })); }
    catch (err) { setError(err.message); }
  }
  async function showDiff(base, target) {
    setError("");
    try { setDiff(await request(`/v1/prompts/${encodeURIComponent(promptId)}/diff?base=${encodeURIComponent(base)}&target=${encodeURIComponent(target)}`)); }
    catch (err) { setError(err.message); }
  }

  if (!detail) return <section className="settings-card">{error ? <div className="error-banner">{error}</div> : tx("正在加载…", "Loading…")}</section>;
  const dirty = draft.trim() !== (detail.effective || "").trim();
  return <section className="settings-card prompt-editor">
    <div className="service-line"><div><h2>{detail.title}</h2><small>{detail.description}</small></div>
      <span className={`status-pill ${detail.customized ? "status-in_progress" : "status-done"}`}>{detail.customized ? tx(`你的版本 ${detail.active_version}`, `Your version ${detail.active_version}`) : tx("默认", "Default")}</span></div>
    {detail.default_changed && <div className="settings-info prompt-warning">{tx("这个 prompt 的系统默认在你修改之后更新过。建议对比后决定：保留你的版本，或恢复默认。", "The system default of this prompt was updated after you changed it. Compare them, then keep your version or restore the default.")}
      <button className="quiet-button" onClick={() => showDiff("effective", "default")}>{tx("对比你的版本与新默认", "Compare your version with the new default")}</button></div>}
    {detail.protected?.length > 0 && <p className="prompt-protected">{tx("系统依赖、保存时必须保留：", "Required by the system; keep these when saving: ")}{detail.protected.map(token => <code key={token}>{token}</code>)}</p>}
    {detail.file && <p className="prompt-protected">{tx("默认文件：", "Default file: ")}<code>backend/prompts/{detail.file}</code></p>}
    <textarea className="prompt-textarea" value={draft} onChange={event => { setDraft(event.target.value); setCheck(null); }} rows={18} spellCheck={false} />
    <div className="prompt-actions">
      <input className="prompt-note" placeholder={tx("这次改了什么（可选）", "What changed (optional)")} value={note} onChange={event => setNote(event.target.value)} />
      <button className="quiet-button" disabled={busy} onClick={validate}>{tx("检查", "Check")}</button>
      <button className="primary-button compact-action" disabled={busy || !dirty} onClick={() => run(() => post(`/v1/prompts/${encodeURIComponent(promptId)}/versions`, { content: draft, note }), tx("已保存为新版本，下一次调用模型时生效。", "Saved as a new version; it applies from the next model call."))}>{tx("保存为新版本", "Save as new version")}</button>
      <button className="quiet-button" disabled={busy || !dirty} onClick={() => setDraft(detail.effective || "")}>{tx("放弃修改", "Discard changes")}</button>
      <button className="quiet-button" disabled={busy || !detail.customized} onClick={() => run(() => post(`/v1/prompts/${encodeURIComponent(promptId)}/restore-default`), tx("已恢复默认；你的版本仍在历史里，随时可以切回。", "Default restored. Your version stays in the history, so you can switch back any time."))}>{tx("恢复默认", "Restore default")}</button>
      <button className="quiet-button" onClick={() => showDiff("default", "effective")}>{tx("与默认对比", "Compare with default")}</button>
    </div>
    {check && <div className={check.problems.length ? "error-banner" : "settings-success"}>
      {check.problems.length ? check.problems.map(problem => <div key={problem}>{problem}</div>) : tx("检查通过。", "Check passed.")}
      <div className="prompt-size">{tx(`约 ${check.tokens} tokens（默认 ${check.default_tokens}）`, `About ${check.tokens} tokens (default ${check.default_tokens})`)}</div></div>}
    {notice && <div className="settings-success">{notice}</div>}
    {error && <div className="error-banner">{error}</div>}
    {diff && <div className="prompt-diff-box"><div className="service-line"><small>{diff.base} → {diff.target}</small><button className="quiet-button" onClick={() => setDiff(null)}>{tx("关闭", "Close")}</button></div><DiffView text={diff.diff} /></div>}
    <h3 className="prompt-subtitle">{tx("版本历史", "Version history")}</h3>
    {detail.history.length === 0 && !detail.legacy_defaults?.length && <small>{tx("还没有你的版本，正在使用默认。", "No versions of yours yet; the default is in use.")}</small>}
    {detail.history.map(version => <div className="tool-list-row" key={version.id}><div className="tool-list-main">
      <strong>{tx("版本 ", "Version ")}{version.version}{version.active ? tx("（正在使用）", " (in use)") : ""}</strong>
      <small>{formatLocalTime(version.created_at)} · {version.note || tx("无说明", "no note")} · {version.source === "migrated" ? tx("从 Agent 管理迁移", "migrated from Agent Management") : version.source === "import" ? tx("导入", "imported") : tx("手动保存", "saved by hand")}{version.based_on_current_default ? "" : tx(" · 基于旧的默认", " · based on an older default")}</small></div>
      <div className="prompt-row-actions"><button className="quiet-button" onClick={() => showDiff("default", version.id)}>{tx("对比默认", "Compare with default")}</button>
        {!version.active && <button className="quiet-button" disabled={busy} onClick={() => run(() => post(`/v1/prompts/${encodeURIComponent(promptId)}/activate`, { version_id: version.id }), tx(`已切换到版本 ${version.version}。`, `Switched to version ${version.version}.`))}>{tx("使用这个版本", "Use this version")}</button>}</div></div>)}
    {(detail.legacy_defaults || []).map(item => <div className="tool-list-row" key={item.release}><div className="tool-list-main">
      <strong>{tx(`V${item.release} 旧版默认`, `V${item.release} default (older)`)}</strong><small>{tx("精简前的原文。如果你觉得新版默认效果变差，可以切回它（会保存为你的一个版本）。", "The original text before it was shortened. If the new default works worse for you, switch back to it (it is saved as one of your versions).")}</small></div>
      <div className="prompt-row-actions"><button className="quiet-button" onClick={() => showDiff(`legacy:${item.release}`, "default")}>{tx("对比新默认", "Compare with new default")}</button>
        <button className="quiet-button" disabled={busy} onClick={() => run(() => post(`/v1/prompts/${encodeURIComponent(promptId)}/use-legacy`, { release: item.release }), tx(`已改用 V${item.release} 旧版默认。`, `Now using the V${item.release} default.`))}>{tx("使用旧版", "Use old version")}</button></div></div>)}
  </section>;
}

function PromptList({ request }) {
  const [data, setData] = useState(null);
  const [selected, setSelected] = useState("role.main_agent");
  // Only the group of the open prompt starts expanded; the others show their title and count.
  const [openLevels, setOpenLevels] = useState(() => new Set(["system"]));
  const toggleLevel = level => setOpenLevels(current => { const next = new Set(current); if (next.has(level)) next.delete(level); else next.add(level); return next; });
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [checkResult, setCheckResult] = useState(null);
  const [preview, setPreview] = useState(null);
  const [previewKey, setPreviewKey] = useState("main_agent");
  const [previewProject, setPreviewProject] = useState("");
  const [projects, setProjects] = useState([]);
  const fileRef = useRef(null);

  const load = useCallback(async () => {
    try { setData(await request("/v1/prompts")); } catch (err) { setError(err.message); }
  }, [request]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { request("/v1/projects").then(result => setProjects(result.items || result.projects || result || [])).catch(() => setProjects([])); }, [request]);

  const groups = useMemo(() => {
    const items = data?.items || [];
    return LEVEL_ORDER.map(level => ({ level, title: data?.levels?.[level] || level, items: items.filter(item => item.level === level) }));
  }, [data]);

  async function checkAll() {
    setError(""); setCheckResult(null);
    try { setCheckResult(await request("/v1/prompts-check", { method: "POST" })); } catch (err) { setError(err.message); }
  }
  async function loadPreview(key = previewKey, project = previewProject) {
    setError("");
    try { setPreview(await request(`/v1/prompts-preview?key=${encodeURIComponent(key)}${project ? `&project_id=${encodeURIComponent(project)}` : ""}`)); }
    catch (err) { setError(err.message); }
  }
  async function exportAll() {
    try {
      const payload = await request("/v1/prompts-export");
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "localagentui-prompts.json";
      link.click();
      URL.revokeObjectURL(link.href);
      setNotice(tx(`已导出 ${payload.prompts.length} 个你改过的 prompt。`, `Exported ${payload.prompts.length} prompt(s) you changed.`));
    } catch (err) { setError(err.message); }
  }
  async function importFile(event) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    try {
      const payload = JSON.parse(await file.text());
      const result = await request("/v1/prompts-import", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      setNotice(tx(`导入 ${result.imported.length} 个${result.skipped.length ? `，跳过 ${result.skipped.length} 个：${result.skipped.map(item => `${item.prompt_id}（${item.reason}）`).join("；")}` : ""}。`, `Imported ${result.imported.length}${result.skipped.length ? `, skipped ${result.skipped.length}: ${result.skipped.map(item => `${item.prompt_id} (${item.reason})`).join("; ")}` : ""}.`));
      await load();
    } catch (err) { setError(tx(`导入失败：${err.message}`, `Import failed: ${err.message}`)); }
  }

  const projectList = Array.isArray(projects) ? projects : [];
  return <>
    {data?.default_changed?.length > 0 && <div className="settings-info prompt-warning">{tx(`有 ${data.default_changed.length} 个你改过的 prompt，系统默认版本已经更新：`, `${data.default_changed.length} prompt(s) you changed have an updated system default: `)}{data.default_changed.map(id => <button key={id} className="breadcrumb-link" onClick={() => setSelected(id)}>{data.items.find(item => item.id === id)?.title || id}</button>)}</div>}
    <div className="prompt-toolbar">
      <button className="quiet-button" onClick={checkAll}>{tx("检查全部", "Check all")}</button>
      <button className="quiet-button" onClick={() => loadPreview()}>{tx("预览拼好的 prompt", "Preview assembled prompt")}</button>
      <button className="quiet-button" onClick={exportAll}>{tx("导出我的修改", "Export my changes")}</button>
      <button className="quiet-button" onClick={() => fileRef.current?.click()}>{tx("导入", "Import")}</button>
      <input ref={fileRef} type="file" accept="application/json" style={{ display: "none" }} onChange={importFile} />
    </div>
    {notice && <div className="settings-success" onClick={() => setNotice("")}>{notice}</div>}
    {error && <div className="error-banner">{error}</div>}
    {checkResult && <section className="settings-card"><div className="service-line"><h2>{tx("检查结果", "Check results")}</h2><button className="quiet-button" onClick={() => setCheckResult(null)}>{tx("关闭", "Close")}</button></div>
      {checkResult.ok ? <div className="settings-success">{tx("所有 prompt 结构完整，大小在合理范围内。", "Every prompt is structurally complete and within a reasonable size.")}</div> : checkResult.problems.map((item, index) => <div className="error-banner" key={index}><b>{item.title}</b>：{item.problem}</div>)}
      <small>{tx(`输入预算 ${checkResult.context_window} tokens（与对话页右上角显示的一致；总上下文 ${checkResult.num_ctx}，其余留给模型回答）。各类调用的固定 prompt 占输入预算的比例：`, `Input budget ${checkResult.context_window} tokens (the same as shown at the top right of the chat page; total context ${checkResult.num_ctx}, the rest is left for the answer). Share of the input budget taken by each call type's fixed prompt:`)}</small>
      {checkResult.sizes.map(item => <div className="tool-list-row" key={item.key}><div className="tool-list-main"><strong>{item.title}</strong></div><span>{item.tokens} {tx("Token ·", "tokens ·")} {(item.share_of_context * 100).toFixed(0)}%</span></div>)}
      <p className="prototype-note">{tx("这里检查的是结构和大小。措辞改动会不会让模型表现更好，只能在真实项目里跑一次才能看出来；改完后建议跑一个之前成功过的项目对比。", "This checks structure and size only. Whether a wording change makes the model do better shows only in a real run; after a change, rerun a project that succeeded before and compare.")}</p></section>}
    {preview && <section className="settings-card"><div className="service-line"><h2>{tx("拼好的 prompt", "Assembled prompt")}</h2><button className="quiet-button" onClick={() => setPreview(null)}>{tx("关闭", "Close")}</button></div>
      <div className="prompt-actions">
        <select value={previewKey} onChange={event => { setPreviewKey(event.target.value); loadPreview(event.target.value, previewProject); }}>{preview.available.map(item => <option key={item.key} value={item.key}>{item.title}</option>)}</select>
        <select value={previewProject} onChange={event => { setPreviewProject(event.target.value); loadPreview(previewKey, event.target.value); }}><option value="">{tx("不带项目", "No project")}</option>{projectList.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select>
        <small>{tx(`${preview.chars} 字符 · 约 ${preview.tokens} tokens（输入预算 ${preview.context_window}）`, `${preview.chars} characters · about ${preview.tokens} tokens (input budget ${preview.context_window})`)}</small></div>
      <pre className="prompt-preview">{preview.text}</pre>
      <small>{tx("实际调用时还会加上对话历史、工具说明和当时的项目状态。", "A real call also adds the chat history, tool descriptions and the project state at that moment.")}</small></section>}
    <div className="prompt-layout">
      <nav className="prompt-nav">{groups.map(group => <div key={group.level}>
        <button type="button" className="prompt-nav-title prompt-nav-toggle" aria-expanded={openLevels.has(group.level)} onClick={() => toggleLevel(group.level)}>
          <span>{openLevels.has(group.level) ? "▾" : "▸"} {group.title} <small>{group.items.length}</small></span>
          {!openLevels.has(group.level) && group.items.some(item => item.default_changed) && <i className="prompt-dot warn" title={tx("其中有默认已更新的 prompt", "Contains a prompt whose default was updated")} />}
        </button>
        {openLevels.has(group.level) && group.items.map(item => <button key={item.id} className={`prompt-nav-item ${selected === item.id ? "active" : ""}`} onClick={() => setSelected(item.id)}>
          <span>{item.title}</span>{item.default_changed ? <i className="prompt-dot warn" title={tx("默认已更新", "Default updated")} /> : item.customized ? <i className="prompt-dot" title={tx("使用你的版本", "Using your version")} /> : null}</button>)}</div>)}</nav>
      <div className="prompt-main">{selected && <PromptEditor key={selected} request={request} promptId={selected} onChanged={load} />}</div>
    </div>
  </>;
}

function PlaybookList({ request }) {
  const [items, setItems] = useState(null);
  const [open, setOpen] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setItems((await request("/v1/playbooks")).items || []); } catch (err) { setError(err.message); }
  }, [request]);
  useEffect(() => { load(); }, [load]);
  async function archive(item) {
    if (!window.confirm(tx(`删除 Playbook「${item.name}」？以后相似的需求不会再提示它。`, `Delete the Playbook "${item.name}"? It will no longer be suggested for similar requests.`))) return;
    try { await request(`/v1/playbooks/${item.id}`, { method: "DELETE" }); await load(); } catch (err) { setError(err.message); }
  }
  if (error) return <div className="error-banner">{error}</div>;
  if (!items) return <div className="settings-info">{tx("正在加载…", "Loading…")}</div>;
  if (!items.length) return <div className="settings-info">{tx("还没有 Playbook。项目全部完成后，在完成通知上点「保存为 Playbook」即可保存。", "No Playbooks yet. When a project is fully done, click \"Save as Playbook\" on the completion notice.")}</div>;
  return items.map(item => <section className="settings-card" key={item.id}>
    <div className="service-line"><div><h2>{item.name}</h2><small>{tx(`${(item.plan?.tasks || []).length} 个任务 · 用过 ${item.use_count} 次 · 成功 ${item.success_count} 次 · 保存于 `, `${(item.plan?.tasks || []).length} task(s) · used ${item.use_count} time(s) · succeeded ${item.success_count} · saved `)}{formatLocalTime(item.created_at)}</small></div>
      <div className="prompt-row-actions"><button className="quiet-button" onClick={() => setOpen(open === item.id ? "" : item.id)}>{open === item.id ? tx("收起", "Collapse") : tx("查看", "View")}</button><button className="quiet-button" onClick={() => archive(item)}>{tx("删除", "Delete")}</button></div></div>
    {open === item.id && <>
      {item.requirements?.length > 0 && <><h3 className="prompt-subtitle">{tx("需求清单", "Requirements")}</h3><ol className="playbook-requirements">{item.requirements.map((text, index) => <li key={index}>{text}</li>)}</ol></>}
      {(item.plan?.tasks || []).map(task => <div className="playbook-task" key={task.task_key}>
        <strong>{task.name}</strong> <small>{task.assigned_agent || tx("自动分配", "auto-assigned")}{task.depends_on?.length ? tx(` · 依赖 ${task.depends_on.join(", ")}`, ` · depends on ${task.depends_on.join(", ")}`) : ""}{tx(" · 交付 ", " · delivers ")}{(task.deliverables || []).join(", ")}</small>
        {(task.method || []).length === 0 ? <small className="playbook-empty">{tx("没有记录到成功的工具调用。", "No successful tool calls were recorded.")}</small> : task.method.map((call, index) => <details key={index}><summary>{index + 1}. {call.tool}</summary>
          <pre className="prompt-preview">{call.arguments?.code ? call.arguments.code : JSON.stringify(call.arguments, null, 2)}</pre></details>)}
      </div>)}
    </>}
  </section>);
}

function GenerationSettings({ request }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => { request("/v1/generation-settings").then(setData).catch(err => setError(err.message)); }, [request]);
  if (error) return <div className="error-banner">{error}</div>;
  if (!data) return <div className="settings-info">{tx("正在加载…", "Loading…")}</div>;
  return <section className="settings-card"><h2>{tx("模型调用设置", "Model call settings")}</h2><p>{tx("每一步是否开启思考，以及采样参数和种子。这里只显示，修改用启动后端前的环境变量。", "Whether each step uses thinking, plus sampling settings and the seed. Shown here only; change them with environment variables before starting the backend.")}</p>
    {Object.entries(data.steps).map(([step, on]) => <div className="tool-list-row" key={step}><div className="tool-list-main"><strong>{STEP_LABELS()[step] || step}</strong><small><code>LOCAL_AGENT_THINK_{step.toUpperCase()}</code></small></div><span className={`status-pill ${on ? "status-done" : "status-pending"}`}>{on ? tx("思考开启", "Thinking on") : tx("思考关闭", "Thinking off")}</span></div>)}
    <div className="tool-list-row"><div className="tool-list-main"><strong>{tx("Main Agent 普通对话", "Main Agent chat")}</strong><small><code>LOCAL_AGENT_MAIN_THINK_MODE</code></small></div><span className="status-pill status-pending">{tx("按原有设置", "unchanged setting")}</span></div>
    <div className="tool-list-row"><div className="tool-list-main"><strong>{tx("固定种子", "Fixed seed")}</strong><small><code>LOCAL_AGENT_SEED</code>{tx("（数字或 off）", " (a number or off)")}</small></div><span>{data.seed ?? tx("关闭", "off")}</span></div>
    <div className="tool-list-row"><div className="tool-list-main"><strong>{tx("思考时的输出上限", "Output limit while thinking")}</strong><small><code>LOCAL_AGENT_THINK_NUM_PREDICT</code>{tx("；用完还没有结果时，会关掉思考重试一次", "; if it runs out before an answer, the call is retried once without thinking")}</small></div><span>{data.thinking_num_predict} {tx("Token", "tokens")}</span></div>
    <div className="tool-list-row"><div className="tool-list-main"><strong>{tx("采样参数", "Sampling")}</strong><small><code>LOCAL_AGENT_SAMPLING</code>{tx("；Qwen3 系列使用模型官方推荐值", "; Qwen3 models use the values recommended on their model card")}</small></div><span>{data.sampling === "qwen3_model_card" ? tx("官方推荐值", "model card values") : tx("运行时默认", "runtime default")}</span></div>
  </section>;
}

export default function PromptsPage({ request }) {
  const [tab, setTab] = useState("prompts");
  return <div className="standard-page prompts-page">
    <div className="page-heading"><div><div className="eyebrow">{tx("提示词管理", "PROMPT MANAGEMENT")}</div><h1>{tx("提示词", "Prompts")}</h1>
      <p>{tx("管理项目以上级别的 prompt：系统级、角色级和流程级。每次保存都是一个新版本，可以对比、回滚、恢复默认。项目级 prompt 在各自的项目页面里管理。", "Manage prompts above project level: system, role and process. Every save is a new version you can compare, roll back or reset to default. Project prompts are managed on each project page.")}</p></div></div>
    <div className="prompt-tabs">{[["prompts", "Prompt"], ["playbooks", "Playbook"], ["generation", tx("模型设置", "Model settings")]].map(([key, label]) =>
      <button key={key} className={`prompt-tab ${tab === key ? "active" : ""}`} onClick={() => setTab(key)}>{label}</button>)}</div>
    {tab === "prompts" ? <PromptList request={request} /> : tab === "playbooks" ? <PlaybookList request={request} /> : <GenerationSettings request={request} />}
  </div>;
}
