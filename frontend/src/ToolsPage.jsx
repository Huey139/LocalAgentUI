import { useEffect, useState } from "react";
import { tx } from "./i18n.js";

// Tool page: built-in tool groups, API tools, keys, Capabilities and system tools.
// Lists stay short; viewing and editing happen in modals.

const STATUS = () => ({
  ready: [tx("就绪", "Ready"), "status-done"],
  available: [tx("可用", "Available"), "status-done"],
  needs_setup: [tx("需要配置", "Needs setup"), "status-warning"],
  disabled: [tx("已停用", "Disabled"), "status-pending"],
  planned: [tx("计划中", "Planned"), "status-pending"],
});
const RISK = () => ({
  read_only: tx("只读", "Read only"),
  workspace_write: tx("写工作区", "Writes the workspace"),
  network_paid: tx("外网 · 可能计费", "Internet · may cost"),
  high: tx("高", "High"),
  low: tx("低", "Low"),
  medium: tx("中", "Medium"),
});
const localName = value => (value && typeof value === "object" ? tx(value.zh || value.en || "", value.en || value.zh || "") : value || "");
const json = value => JSON.stringify(value ?? {}, null, 2);

function StatusPill({ status }) {
  const [label, className] = STATUS()[status] || [status, "status-pending"];
  return <span className={`status-pill ${className}`}>{label}</span>;
}

function Modal({ title, eyebrow, subtitle, onClose, busy, children, wide }) {
  return <div className="runtime-modal-backdrop" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget && !busy) onClose(); }}>
    <section className={`runtime-modal tool-modal ${wide ? "tool-modal-wide" : ""}`} role="dialog" aria-modal="true" aria-label={title}>
      <div className="runtime-modal-header"><div>{eyebrow && <div className="eyebrow">{eyebrow}</div>}<h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div><button type="button" className="runtime-modal-close" onClick={onClose} disabled={busy} aria-label={tx("关闭", "Close")}>×</button></div>
      {children}
    </section>
  </div>;
}

function Tabs({ tabs, value, onChange }) {
  return <div className="tool-tabs" role="tablist">{tabs.map(([key, label]) => <button key={key} type="button" role="tab" aria-selected={value === key} className={value === key ? "active" : ""} onClick={() => onChange(key)}>{label}</button>)}</div>;
}

function Problems({ items }) {
  return items?.length ? <ul className="tool-problems">{items.map(item => <li key={item}>{item}</li>)}</ul> : null;
}

function TestPanel({ run, initial, hint }) {
  const [argsText, setArgsText] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  async function go() {
    setBusy(true); setResult(null);
    try {
      let args = {};
      if (argsText.trim()) { args = JSON.parse(argsText); if (!args || typeof args !== "object" || Array.isArray(args)) throw new Error(tx("参数必须是 JSON 对象。", "Arguments must be a JSON object.")); }
      setResult(await run(args));
    } catch (err) { setResult({ success: false, error: err.message }); }
    finally { setBusy(false); }
  }
  return <div className="tool-test">
    {hint && <p className="tool-hint">{hint}</p>}
    <label className="settings-field">{tx("参数（JSON）", "Arguments (JSON)")}<textarea rows={4} spellCheck={false} value={argsText} onChange={e => setArgsText(e.target.value)} /></label>
    <div className="page-actions"><button type="button" className="primary-action" onClick={go} disabled={busy}>{busy ? tx("调用中…", "Calling…") : tx("调用一次", "Run once")}</button></div>
    {result && <div className={result.success ? "settings-info" : "error-banner"}>
      <strong>{result.success ? tx("成功", "Succeeded") : tx("失败", "Failed")}</strong>{result.duration_ms != null && <span> · {result.duration_ms} ms</span>}
      <pre className="tool-test-output">{result.success ? json(result.result) : result.error}</pre>
    </div>}
  </div>;
}

function LibrariesPanel({ request, onChanged }) {
  const [data, setData] = useState(null);
  const [job, setJob] = useState(null);
  const [spec, setSpec] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function load() {
    try { const value = await request("/python-packages"); setData(value); if (value.job) setJob(value.job); }
    catch (err) { setError(err.message); }
  }
  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (!job || job.status !== "running") return undefined;
    const timer = setTimeout(async () => {
      try { const next = (await request(`/python-packages/jobs/${job.job_id}`)).job; setJob(next); if (next.status !== "running") { await load(); onChanged?.(); } }
      catch (err) { setError(err.message); }
    }, 2000);
    return () => clearTimeout(timer);
  }, [job]);
  async function install(packages) {
    setError("");
    try { setJob((await request("/python-packages/install", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ packages }) })).job); }
    catch (err) { setError(err.message); }
  }
  async function setAuto(value) {
    setBusy(true); setError("");
    try { setData(await request("/python-packages/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ auto_install: value }) })); }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  async function addCustom() {
    if (!spec.trim()) return;
    if (!window.confirm(tx(`把「${spec.trim()}」加入批准清单？加入后 Agent 可以请求安装它。只添加你确认可信的包，注意拼写。`, `Add "${spec.trim()}" to the approved list? Agents can then request it. Add only packages you trust, and check the spelling.`))) return;
    setBusy(true); setError("");
    try { setData(await request("/python-packages/custom", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ spec: spec.trim() }) })); setSpec(""); }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  async function removeCustom(name) {
    setBusy(true); setError("");
    try { setData(await request(`/python-packages/custom/${encodeURIComponent(name)}`, { method: "DELETE" })); }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  if (!data) return <div className="tool-modal-body">{error ? <div className="error-banner">{error}</div> : <div className="settings-info">{tx("加载中…", "Loading…")}</div>}</div>;
  const running = job?.status === "running";
  const row = (item, removable) => <div className="tool-package-row" key={item.name}>
    <div><strong>{item.name}</strong><small>{item.about}{item.about ? " · " : ""}<code>{item.spec}</code></small></div>
    {item.installed ? <span className="status-pill status-done">{item.installed}</span> : <span className="status-pill status-pending">{tx("未安装", "Not installed")}</span>}
    {!item.installed && <button type="button" className="secondary-action" disabled={running} onClick={() => install([item.name])}>{tx("安装", "Install")}</button>}
    {removable && <button type="button" className="secondary-action danger-action" disabled={busy} onClick={() => removeCustom(item.name)}>{tx("移出清单", "Remove")}</button>}
  </div>;
  return <div className="tool-modal-body">
    <p className="tool-hint">{tx("python_run 只能用已安装的库。系统只安装批准清单里的包，装进后端自己的 Python 环境：", "python_run can use installed libraries only. The system installs packages from the approved list into the backend's own Python environment: ")}<code>{data.python}</code></p>
    <label className="settings-field tool-check"><input type="checkbox" checked={data.auto_install} disabled={busy} onChange={e => setAuto(e.target.checked)} />{tx("允许 Agent 自动安装清单里的库（不再逐次确认）", "Let Agents install listed libraries without asking each time")}</label>
    {data.requests.length > 0 && <div className="tool-setup-banner"><strong>{tx("等待你确认的安装请求", "Install requests waiting for you")}</strong><ul>{data.requests.map(item => <li key={item.request_id}>{item.requested_by}：{item.packages.join(", ")}{item.reason ? ` — ${item.reason}` : ""} <button type="button" className="link-button" disabled={running} onClick={() => install(item.packages)}>{tx("安装", "Install")}</button></li>)}</ul></div>}
    {data.bundles.map(bundle => { const missing = bundle.packages.filter(item => !item.installed).map(item => item.name); return <section key={bundle.id} className="tool-package-bundle">
      <div className="tool-inline-actions"><div><h3>{bundle.name}</h3><small className="tool-hint">{bundle.description}</small></div>{missing.length > 0 && <button type="button" className="primary-action" disabled={running} onClick={() => install(missing)}>{tx(`安装缺少的 ${missing.length} 个`, `Install the ${missing.length} missing`)}</button>}</div>
      {bundle.packages.map(item => row(item, false))}
    </section>; })}
    <section className="tool-package-bundle"><h3>{tx("你添加的包", "Packages you added")}</h3>
      {data.custom.length ? data.custom.map(item => row(item, true)) : <small className="tool-hint">{tx("还没有。", "None yet.")}</small>}
      <div className="tool-inline-actions"><input className="tool-package-input" value={spec} onChange={e => setSpec(e.target.value)} placeholder={tx("包名，可带版本，比如 prophet>=1.1", "Package name, optional version, e.g. prophet>=1.1")} /><button type="button" className="secondary-action" disabled={busy || !spec.trim()} onClick={addCustom}>{tx("加入清单", "Add to list")}</button></div>
    </section>
    {error && <div className="error-banner">{error}</div>}
    {job && <div className={job.status === "failed" ? "error-banner" : "settings-info"}><strong>{job.status === "running" ? tx(`正在安装 ${job.packages.join(", ")}…`, `Installing ${job.packages.join(", ")}…`) : job.status === "succeeded" ? tx("安装完成", "Installed") : tx("安装失败", "Install failed")}</strong>
      {job.status === "succeeded" && <span> · {Object.entries(job.installed || {}).map(([name, version]) => `${name} ${version}`).join(", ")}</span>}
      {job.log && <pre className="tool-test-output">{job.log.split("\n").slice(-25).join("\n")}</pre>}</div>}
  </div>;
}

function GroupModal({ group, catalog, request, onClose, onSaved, initialTab }) {
  const [tab, setTab] = useState(initialTab || "overview");
  const [enabled, setEnabled] = useState(group.config.enabled);
  const [provider, setProvider] = useState(group.config.provider);
  const [settings, setSettings] = useState(group.config.settings || {});
  const [description, setDescription] = useState(group.config.model_description || "");
  const [hints, setHints] = useState((group.config.scene_hints || []).join(", "));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const editable = !group.planned;
  async function save() {
    setBusy(true); setError("");
    try {
      const payload = { settings };
      if (group.can_disable) payload.enabled = enabled;
      if (group.providers.length) payload.provider = provider;
      if (group.default_model_description) payload.model_description = description;
      if (group.default_scene_hints.length) payload.scene_hints = hints.split(/[,，]/).map(v => v.trim()).filter(Boolean);
      await request(`/tool-groups/${group.group_id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      await onSaved(tx("已保存。", "Saved."));
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  const capabilityNames = group.capabilities.map(id => { const item = catalog.capabilities.find(cap => cap.capability_id === id); return item ? tx(item.name_zh || item.name, item.name) : id; });
  const tabs = [["overview", tx("概览", "Overview")], ...(editable ? [["config", tx("配置", "Settings")]] : []), ["permissions", tx("权限", "Access")], ...(group.group_id === "python" ? [["libraries", tx("库", "Libraries")]] : []), ...(group.group_id === "web_search" ? [["test", tx("测试", "Test")]] : [])];
  return <Modal title={group.name} eyebrow={tx("内置工具", "BUILT-IN TOOL")} subtitle={group.description} onClose={onClose} busy={busy} wide>
    <Tabs tabs={tabs} value={tab} onChange={setTab} />
    {tab === "overview" && <div className="tool-modal-body">
      <div className="tool-facts">
        <div><span>{tx("状态", "Status")}</span><StatusPill status={group.status} /></div>
        <div><span>{tx("风险", "Risk")}</span><strong>{RISK()[group.risk] || group.risk}</strong></div>
        <div><span>{tx("提供方", "Provider")}</span><strong>{group.providers.find(item => item.id === group.config.provider)?.name || tx("本机", "This computer")}</strong></div>
      </div>
      <Problems items={group.status === "needs_setup" ? group.problems : []} />
      <h3>{tx("包含的工具", "Tools in this group")}</h3>
      <div className="tool-chips">{group.functions.map(name => <code key={name}>{name}</code>)}</div>
      {group.baseline && <p className="tool-hint">{tx("每个 Agent 都有这一组工具，不能停用。", "Every Agent has this group; it cannot be disabled.")}</p>}
    </div>}
    {tab === "config" && <div className="tool-modal-body tool-editor-grid">
      {group.can_disable && <label className="settings-field tool-field-wide tool-check"><input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />{tx("启用这一组工具", "Enable this tool group")}</label>}
      {group.providers.length > 0 && <label className="settings-field tool-field-wide">{tx("提供方", "Provider")}<select value={provider} onChange={e => setProvider(e.target.value)}>{group.providers.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
        {group.providers.filter(item => item.id === provider).map(item => <small key={item.id}>{item.note}{item.credential && <> {tx("需要的凭据：", "Credential: ")}<code>{item.credential}</code>{tx("（在「密钥与连接」里填写）", " (set it under Keys & connections)")}</>}{item.missing?.length ? <> {tx("缺少：", "Missing: ")}{item.missing.join(", ")}</> : null}</small>)}
      </label>}
      {group.settings.map(setting => <label className="settings-field" key={setting.key}>{setting.label}<input type="number" min={setting.min} max={setting.max} value={settings[setting.key] ?? setting.default} onChange={e => setSettings({ ...settings, [setting.key]: e.target.value === "" ? "" : Number(e.target.value) })} /><small>{tx("默认", "Default")} {setting.default}</small></label>)}
      {group.default_model_description && <label className="settings-field tool-field-wide">{tx("给模型看的说明", "Description the model reads")}<textarea rows={5} value={description} onChange={e => setDescription(e.target.value)} />
        <span className="tool-inline-actions"><small>{group.config.model_description_customised ? tx("已修改过。", "Customised.") : tx("正在使用默认说明。", "Using the default.")}</small><button type="button" className="secondary-action" onClick={() => setDescription(group.default_model_description)}>{tx("恢复默认", "Restore default")}</button></span></label>}
      {group.default_scene_hints.length > 0 && <label className="settings-field tool-field-wide">{tx("适用场景（逗号分隔）", "Scene hints (comma separated)")}<textarea rows={3} value={hints} onChange={e => setHints(e.target.value)} />
        <span className="tool-inline-actions"><small>{tx("消息里出现这些词时，Main Agent 会拿到这个工具。", "When a message contains one of these words, the Main Agent gets this tool.")}</small><button type="button" className="secondary-action" onClick={() => setHints(group.default_scene_hints.join(", "))}>{tx("恢复默认", "Restore default")}</button></span></label>}
      {error && <div className="error-banner tool-field-wide">{error}</div>}
      <div className="tool-field-wide page-actions"><button type="button" className="primary-action" onClick={save} disabled={busy}>{busy ? tx("保存中…", "Saving…") : tx("保存", "Save")}</button></div>
    </div>}
    {tab === "permissions" && <div className="tool-modal-body">
      <h3>{tx("属于的 Capability", "Capabilities that include it")}</h3>
      <div className="tool-chips">{capabilityNames.length ? capabilityNames.map(name => <span key={name}>{name}</span>) : <small>{group.baseline ? tx("基本权限，不需要 Capability。", "Basic access; no Capability needed.") : "—"}</small>}</div>
      <h3>{tx("有权限的 Agent", "Agents with access")}</h3>
      <div className="tool-chips">{group.agents.length ? group.agents.map(name => <span key={name}>{name}</span>) : <small>{tx("还没有 Agent。在 Agent 页面给 Agent 分配上面的 Capability。", "None yet. Assign one of the Capabilities above on the Agents page.")}</small>}</div>
    </div>}
    {tab === "libraries" && <LibrariesPanel request={request} onChanged={() => onSaved(null)} />}
    {tab === "test" && <div className="tool-modal-body"><TestPanel initial={json({ query: tx("奥克兰今天天气", "Auckland weather today") })} hint={tx("会实际搜索一次，计入搜索服务的用量。", "This runs one real search and counts towards the search service's quota.")} run={args => request(`/tool-groups/${group.group_id}/test`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ arguments: args }) })} /></div>}
  </Modal>;
}

const EMPTY_API = { name: "", description: "", category: "api", endpoint: "", method: "GET", parameters: {}, required: [], credential_env: "", credential_id: "", auth_type: "none", auth_name: "", fixed_params: {}, result_fields: [], scene_hints: [], local_service: false };

function ApiToolModal({ tool, catalog, request, onClose, onSaved }) {
  const isNew = !tool.tool_id;
  const [tab, setTab] = useState(isNew ? "config" : "overview");
  const [draft, setDraft] = useState({ ...EMPTY_API, ...tool, auth_type: tool.auth_type || (tool.credential_env || tool.credential_id ? "bearer" : "none") });
  const [parametersText, setParametersText] = useState(json(tool.parameters || {}));
  const [fixedText, setFixedText] = useState(json(tool.fixed_params || {}));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const set = patch => setDraft(current => ({ ...current, ...patch }));
  const list = text => text.split(/[,，]/).map(v => v.trim()).filter(Boolean);
  async function save() {
    setBusy(true); setError("");
    try {
      const parameters = JSON.parse(parametersText || "{}");
      const fixed = JSON.parse(fixedText || "{}");
      if (!parameters || Array.isArray(parameters) || typeof parameters !== "object") throw new Error(tx("参数必须是 JSON 对象。", "Parameters must be a JSON object."));
      if (!fixed || Array.isArray(fixed) || typeof fixed !== "object") throw new Error(tx("固定参数必须是 JSON 对象。", "Fixed parameters must be a JSON object."));
      const keys = ["name", "description", "category", "endpoint", "method", "function_name", "required", "credential_env", "credential_id", "auth_type", "auth_name", "result_fields", "scene_hints", "local_service"];
      const payload = Object.fromEntries(keys.map(key => [key, draft[key]]));
      Object.assign(payload, { parameters, fixed_params: fixed });
      if (payload.auth_type === "none") { payload.credential_id = ""; payload.credential_env = ""; }
      await request(isNew ? "/tools" : `/tools/${tool.tool_id}`, { method: isNew ? "POST" : "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      await onSaved(isNew ? tx("已添加。新工具默认停用，测试通过后再启用。", "Added. New tools start disabled; enable it after a successful test.") : tx("已保存。", "Saved."));
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  const tabs = isNew ? [["config", tx("配置", "Settings")]] : [["overview", tx("概览", "Overview")], ["config", tx("配置", "Settings")], ["permissions", tx("权限", "Access")], ["test", tx("测试", "Test")]];
  const exampleArgs = Object.fromEntries(Object.keys(tool.parameters || {}).map(key => [key, ""]));
  return <Modal title={isNew ? tx("新建 API 工具", "New API tool") : tool.name} eyebrow={tx("API 工具", "API TOOL")} subtitle={isNew ? tx("填写一个 HTTPS 接口。工具 ID 和版本由系统生成。", "Describe an HTTPS endpoint. The tool ID and version are generated.") : `${tool.method} · ${tool.endpoint}`} onClose={onClose} busy={busy} wide>
    <Tabs tabs={tabs} value={tab} onChange={setTab} />
    {tab === "overview" && <div className="tool-modal-body">
      <div className="tool-facts">
        <div><span>{tx("状态", "Status")}</span><StatusPill status={tool.status} /></div>
        <div><span>{tx("函数名", "Function name")}</span><strong><code>{tool.function_name}</code></strong></div>
        <div><span>{tx("版本", "Version")}</span><strong>v{tool.version}</strong></div>
      </div>
      <Problems items={tool.status === "needs_setup" ? tool.problems : []} />
      <h3>{tx("给模型看的说明", "Description the model reads")}</h3><p className="tool-hint">{tool.description}</p>
      <h3>{tx("参数", "Parameters")}</h3><div className="tool-chips">{Object.keys(tool.parameters || {}).length ? Object.keys(tool.parameters).map(key => <code key={key}>{key}{(tool.required || []).includes(key) ? " *" : ""}</code>) : <small>{tx("没有参数", "None")}</small>}</div>
    </div>}
    {tab === "config" && <div className="tool-modal-body tool-editor-grid">
      <label className="settings-field">{tx("名称", "Name")} *<input maxLength={80} value={draft.name} onChange={e => set({ name: e.target.value })} /></label>
      <label className="settings-field">{tx("类别", "Category")}<select value={draft.category} onChange={e => set({ category: e.target.value })}>{["search", "api", "database", "file", "code", "other"].map(value => <option key={value} value={value}>{value}</option>)}</select></label>
      <label className="settings-field tool-field-wide">{tx("给模型看的说明", "Description the model reads")} *<textarea rows={3} maxLength={500} value={draft.description} onChange={e => set({ description: e.target.value })} placeholder={tx("它返回什么、什么时候该用它。至少 20 个字。", "What it returns and when to use it. At least 20 characters.")} /></label>
      <label className="settings-field tool-field-wide">{tx("地址", "Endpoint")} *<input value={draft.endpoint} onChange={e => set({ endpoint: e.target.value })} placeholder={draft.local_service ? "http://localhost:8080/search" : "https://api.example.com/v1/weather"} /></label>
      <label className="settings-field tool-field-wide tool-check"><input type="checkbox" checked={!!draft.local_service} onChange={e => set({ local_service: e.target.checked })} />{tx("本机服务（localhost / 127.0.0.1）", "Service on this computer (localhost / 127.0.0.1)")}</label>
      {draft.local_service && <div className="settings-info tool-field-wide">{tx("打开后，模型可以通过这个工具访问你电脑上的这个地址。只填你自己运行、信任的服务；局域网里的其他地址仍然不允许。", "With this on, the model can reach this address on your computer through the tool. Use it only for a service you run and trust; other LAN addresses stay blocked.")}</div>}
      <label className="settings-field">{tx("请求方式", "Method")}<select value={draft.method} onChange={e => set({ method: e.target.value })}><option>GET</option><option>POST</option></select></label>
      <label className="settings-field">{tx("认证方式", "Authentication")}<select value={draft.auth_type} onChange={e => set({ auth_type: e.target.value })}>
        <option value="none">{tx("无", "None")}</option><option value="bearer">{tx("Bearer 请求头", "Bearer header")}</option><option value="header">{tx("自定义请求头", "Custom header")}</option><option value="query">{tx("查询参数", "Query parameter")}</option></select></label>
      {(draft.auth_type === "header" || draft.auth_type === "query") && <label className="settings-field">{draft.auth_type === "header" ? tx("请求头名称", "Header name") : tx("参数名称", "Parameter name")}<input value={draft.auth_name} onChange={e => set({ auth_name: e.target.value })} placeholder={draft.auth_type === "header" ? "X-API-KEY" : "api_key"} /></label>}
      {draft.auth_type !== "none" && <label className="settings-field">{tx("凭据", "Credential")}<select value={draft.credential_id || ""} onChange={e => set({ credential_id: e.target.value, credential_env: e.target.value ? "" : draft.credential_env })}>
        <option value="">{draft.credential_env ? `${tx("环境变量", "Environment variable")} ${draft.credential_env}` : tx("选择一个凭据", "Pick a credential")}</option>
        {catalog.credentials.map(item => <option key={item.credential_id} value={item.credential_id}>{localName(item.name)} · {item.configured ? item.masked : tx("未配置", "not set")}</option>)}</select>
        <small>{tx("没有合适的？先在「密钥与连接」里新建一条。", "None fits? Add one under Keys & connections first.")}</small></label>}
      <label className="settings-field tool-field-wide">{tx("模型填写的参数（JSON Schema properties）", "Parameters the model fills in (JSON Schema properties)")}<textarea rows={5} spellCheck={false} value={parametersText} onChange={e => setParametersText(e.target.value)} placeholder={'{ "q": { "type": "string", "description": "City name" } }'} /></label>
      <label className="settings-field">{tx("必填参数（逗号分隔）", "Required parameters (comma separated)")}<input value={(draft.required || []).join(", ")} onChange={e => set({ required: list(e.target.value) })} /></label>
      <label className="settings-field">{tx("固定参数（JSON，每次都带上）", "Fixed parameters (JSON, sent every time)")}<textarea rows={3} spellCheck={false} value={fixedText} onChange={e => setFixedText(e.target.value)} placeholder={'{ "units": "metric" }'} /></label>
      <label className="settings-field">{tx("返回结果只保留这些字段（逗号分隔，可选）", "Keep only these result fields (comma separated, optional)")}<input value={(draft.result_fields || []).join(", ")} onChange={e => set({ result_fields: list(e.target.value) })} placeholder="main.temp, weather.0.description" /></label>
      <label className="settings-field">{tx("适用场景（逗号分隔，可选）", "Scene hints (comma separated, optional)")}<input value={(draft.scene_hints || []).join(", ")} onChange={e => set({ scene_hints: list(e.target.value) })} placeholder={tx("天气, weather", "weather, 天气")} /></label>
      {error && <div className="error-banner tool-field-wide">{error}</div>}
      <div className="tool-field-wide page-actions"><button type="button" className="primary-action" onClick={save} disabled={busy}>{busy ? tx("保存中…", "Saving…") : isNew ? tx("添加", "Add") : tx("保存", "Save")}</button></div>
    </div>}
    {tab === "permissions" && <div className="tool-modal-body">
      <p className="tool-hint">{tx("API 工具不属于任何 Capability。Main Agent 在问题需要时会拿到它；Specialist 要在 Agent 页面的「Direct Tool Assignment」里单独授权。", "API tools belong to no Capability. The Main Agent gets them when a request needs them; a Specialist needs a Direct Tool Assignment on the Agents page.")}</p>
      <h3>{tx("有权限的 Agent", "Agents with access")}</h3><div className="tool-chips">{(tool.agents || []).map(name => <span key={name}>{name}</span>)}</div>
    </div>}
    {tab === "test" && <div className="tool-modal-body"><TestPanel initial={json(exampleArgs)} hint={tool.enabled ? "" : tx("工具还没启用，也可以在这里测试。", "The tool is not enabled yet; you can still test it here.")} run={args => request(`/tools/${tool.tool_id}/test`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ arguments: args }) })} /></div>}
  </Modal>;
}

function KeyModal({ credential, request, onClose, onSaved }) {
  const isNew = !credential.credential_id;
  const [id, setId] = useState(credential.credential_id || "");
  const [name, setName] = useState(isNew ? "" : localName(credential.name));
  const [type, setType] = useState(credential.type || "api_key");
  const [env, setEnv] = useState(credential.env || "");
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [testResult, setTestResult] = useState(null);
  async function save() {
    setBusy(true); setError("");
    try {
      const payload = credential.builtin ? { value } : { value: value || undefined, name, type, env };
      if (credential.builtin && !value) throw new Error(tx("请粘贴新的 key。", "Paste the new key."));
      await request(`/credentials/${encodeURIComponent(id)}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      await onSaved(tx("已保存。页面上只显示末 4 位。", "Saved. Only the last 4 characters are shown."));
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  async function removeValue() {
    if (!window.confirm(tx("删除这台电脑上保存的值？.env 里的值不受影响。", "Delete the value stored on this computer? A value in .env is not affected."))) return;
    setBusy(true); setError("");
    try { await request(`/credentials/${encodeURIComponent(id)}`, { method: "DELETE" }); await onSaved(tx("已删除保存的值。", "Stored value deleted.")); }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  async function test() {
    setBusy(true); setTestResult(null);
    try { setTestResult(await request(`/credentials/${encodeURIComponent(id)}/test`, { method: "POST" })); }
    catch (err) { setTestResult({ success: false, error: err.message }); }
    finally { setBusy(false); }
  }
  return <Modal title={isNew ? tx("新建凭据", "New credential") : localName(credential.name)} eyebrow={tx("密钥与连接", "KEYS & CONNECTIONS")} subtitle={tx("保存在本机的 ~/AgentWorkspace/.agent_state/secrets.json，只有你能读，不会进入 Git。", "Stored on this computer in ~/AgentWorkspace/.agent_state/secrets.json, readable only by you, never in Git.")} onClose={onClose} busy={busy}>
    <div className="tool-modal-body tool-editor-grid">
      {!isNew && <div className="tool-facts tool-field-wide">
        <div><span>{tx("状态", "Status")}</span><strong>{credential.configured ? `${tx("已配置", "Set")} · ${credential.masked}` : tx("未配置", "Not set")}</strong></div>
        <div><span>{tx("来源", "Source")}</span><strong>{credential.source === "env" ? tx(`.env（${credential.env}）`, `.env (${credential.env})`) : credential.source === "page" ? tx("本页面", "This page") : "—"}</strong></div>
        <div><span>{tx("使用它的工具", "Used by")}</span><strong>{(credential.used_by || []).join(", ") || "—"}</strong></div>
      </div>}
      {credential.source === "env" && <div className="settings-info tool-field-wide">{tx(`.env 里的 ${credential.env} 优先生效；这里保存的值只在 .env 没有设置时使用。`, `${credential.env} in .env takes priority; a value saved here is used only when .env has none.`)}</div>}
      {isNew && <label className="settings-field">ID *<input value={id} onChange={e => setId(e.target.value.toLowerCase())} placeholder="openweather" /><small>{tx("小写字母、数字和 _，保存后不能改。", "Lowercase letters, digits and _; fixed once saved.")}</small></label>}
      {!credential.builtin && <label className="settings-field">{tx("名称", "Name")}<input value={name} onChange={e => setName(e.target.value)} placeholder="OpenWeather key" /></label>}
      {!credential.builtin && <label className="settings-field">{tx("类型", "Type")}<select value={type} onChange={e => setType(e.target.value)}><option value="api_key">API key</option><option value="bearer">Bearer token</option><option value="basic">{tx("用户名:密码", "username:password")}</option></select></label>}
      {!credential.builtin && <label className="settings-field">{tx(".env 变量名（可选）", ".env variable (optional)")}<input value={env} onChange={e => setEnv(e.target.value.toUpperCase())} placeholder="OPENWEATHER_API_KEY" /></label>}
      <label className="settings-field tool-field-wide">{credential.configured ? tx("换成新的值", "Replace with a new value") : tx("值", "Value")}<input type="password" autoComplete="off" value={value} onChange={e => setValue(e.target.value)} placeholder={credential.configured ? tx("留空则不改", "Leave empty to keep the current one") : ""} /></label>
      {error && <div className="error-banner tool-field-wide">{error}</div>}
      {testResult && <div className={`${testResult.success ? "settings-info" : "error-banner"} tool-field-wide`}><strong>{testResult.success ? tx("可用", "Works") : tx("不可用", "Failed")}</strong><pre className="tool-test-output">{testResult.success ? json(testResult.result) : testResult.error}</pre></div>}
      <div className="tool-field-wide page-actions">
        <button type="button" className="primary-action" onClick={save} disabled={busy}>{tx("保存", "Save")}</button>
        {!isNew && credential.configured && <button type="button" className="secondary-action" onClick={test} disabled={busy}>{tx("测试", "Test")}</button>}
        {!isNew && credential.source === "page" && <button type="button" className="secondary-action danger-action" onClick={removeValue} disabled={busy}>{tx("删除保存的值", "Delete stored value")}</button>}
      </div>
    </div>
  </Modal>;
}

export default function ToolManagementPage({ request }) {
  const [catalog, setCatalog] = useState(null);
  const [tab, setTab] = useState("builtin");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [modal, setModal] = useState(null);
  async function load() {
    try { setCatalog(await request("/tool-catalog")); setError(""); }
    catch (err) { setError(err.message); }
  }
  useEffect(() => { load(); }, []);
  async function saved(message) {
    // A null message refreshes the page behind the modal and keeps the modal open.
    if (message !== null) { setModal(null); setNotice(message); }
    await load();
  }
  async function toggleApi(tool) {
    try { await request(`/tools/${tool.tool_id}/status`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled: !tool.enabled }) }); await load(); }
    catch (err) { setError(err.message); }
  }
  async function removeApi(tool) {
    if (!window.confirm(tx(`删除 API 工具「${tool.name}」？`, `Delete the API tool "${tool.name}"?`))) return;
    try { await request(`/tools/${tool.tool_id}`, { method: "DELETE" }); setNotice(tx("已删除。", "Deleted.")); await load(); }
    catch (err) { setError(err.message); }
  }
  const counts = catalog ? { builtin: catalog.builtin.length, api: catalog.api.length, keys: catalog.credentials.length, capabilities: catalog.capabilities.length, system: catalog.system.length } : {};
  const tabs = [["builtin", tx("内置工具", "Built-in tools")], ["api", tx("API 工具", "API tools")], ["keys", tx("密钥与连接", "Keys & connections")], ["capabilities", "Capability"], ["system", tx("系统工具", "System tools")]].map(([key, label]) => [key, catalog ? `${label} ${counts[key]}` : label]);
  const duplicateSearch = catalog?.api.filter(item => item.category === "search" || /serpapi|google/i.test(`${item.endpoint} ${item.name}`)) || [];
  return <div className="standard-page tool-page">
    <div className="page-heading"><div><div className="eyebrow">{tx("工具注册表", "TOOL REGISTRY")}</div><h1>{tx("工具管理", "Tool Management")}</h1><p>{tx("Agent 能调用的所有工具都在这里：内置工具可以配置，API 工具可以自己添加；Capability 决定哪些 Agent 能用。", "Every tool an Agent can call lives here: configure built-in tools, add your own API tools; Capabilities decide which Agents may use them.")}</p></div>
      {tab === "api" && <button className="primary-action" onClick={() => setModal({ kind: "api", tool: EMPTY_API })}>＋ {tx("新建 API 工具", "New API tool")}</button>}
      {tab === "keys" && <button className="primary-action" onClick={() => setModal({ kind: "key", credential: { type: "api_key" } })}>＋ {tx("新建凭据", "New credential")}</button>}
    </div>
    {catalog?.setup_needed?.length > 0 && <section className="tool-setup-banner"><strong>{tx("需要配置", "Needs setup")}</strong><ul>{catalog.setup_needed.map(item => <li key={`${item.kind}-${item.id}`}><button type="button" className="link-button" onClick={() => {
          if (item.kind === "packages") { setTab("builtin"); setModal({ kind: "group", group: catalog.builtin.find(group => group.group_id === "python"), tab: "libraries" }); return; }
          const target = item.kind === "builtin" ? catalog.builtin.find(group => group.group_id === item.id) : catalog.api.find(tool => tool.tool_id === item.id); setTab(item.kind === "builtin" ? "builtin" : "api"); setModal(item.kind === "builtin" ? { kind: "group", group: target } : { kind: "api", tool: target }); }}>{item.name}</button>{tx("：", ": ")}{item.problems.join(" ")}</li>)}</ul></section>}
    <Tabs tabs={tabs} value={tab} onChange={setTab} />
    {error && <div className="error-banner">{error}</div>}{notice && <div className="settings-info">{notice}</div>}
    {!catalog ? <div className="settings-info">{tx("加载中…", "Loading…")}</div> : <section className="settings-card">
      {tab === "builtin" && catalog.builtin.map(group => <div className="tool-list-row tool-list-clickable" key={group.group_id} onClick={() => setModal({ kind: "group", group })}>
        <div className="tool-list-main"><strong>{group.name}</strong><small>{group.description}</small><small>{group.providers.find(item => item.id === group.config.provider)?.name || tx("本机", "This computer")} · {RISK()[group.risk] || group.risk} · {group.agents.length ? group.agents.join(", ") : tx("还没有 Agent 使用", "no Agent uses it yet")}</small>{group.libraries_missing?.length > 0 && <small className="tool-problem-line">{tx(`未安装的库：${group.libraries_missing.join("、")}（打开后在「库」里安装）`, `Libraries not installed: ${group.libraries_missing.join(", ")} (open it and install them under Libraries)`)}</small>}</div>
        <StatusPill status={group.status} /><button type="button" className="secondary-action" onClick={event => { event.stopPropagation(); setModal({ kind: "group", group }); }}>{tx("查看", "Open")}</button></div>)}
      {tab === "api" && <>{duplicateSearch.length > 0 && catalog.builtin.some(group => group.group_id === "web_search") && <div className="settings-info">{tx(`${duplicateSearch.map(item => `「${item.name}」`).join("")}看起来和内置的网页搜索重复。它是你自己定义的工具，升级不会改动它，删不删由你决定。`, `${duplicateSearch.map(item => `"${item.name}"`).join(", ")} looks like a duplicate of the built-in web search. It is your own tool: upgrades leave it alone, and deleting it is up to you.`)}</div>}
        {catalog.api.length ? catalog.api.map(tool => <div className="tool-list-row tool-list-clickable" key={tool.tool_id} onClick={() => setModal({ kind: "api", tool })}>
          <div className="tool-list-main"><strong>{tool.name}</strong><small>{tool.method} · {tool.endpoint}{tool.local_service ? ` · ${tx("本机服务", "local service")}` : ""}</small><small>{tool.agents.join(", ")}</small></div>
          <StatusPill status={tool.status} />
          <button type="button" className="secondary-action" onClick={event => { event.stopPropagation(); toggleApi(tool); }}>{tool.enabled ? tx("停用", "Disable") : tx("启用", "Enable")}</button>
          <button type="button" className="secondary-action danger-action" onClick={event => { event.stopPropagation(); removeApi(tool); }}>{tx("删除", "Delete")}</button></div>) : <div className="settings-info">{tx("还没有 API 工具。点右上角「新建 API 工具」接入一个 HTTPS 接口，比如天气或汇率。", "No API tools yet. Use \"New API tool\" at the top right to connect an HTTPS endpoint, such as weather or exchange rates.")}</div>}</>}
      {tab === "keys" && (catalog.credentials.length ? catalog.credentials.map(item => <div className="tool-list-row tool-list-clickable" key={item.credential_id} onClick={() => setModal({ kind: "key", credential: item })}>
        <div className="tool-list-main"><strong>{localName(item.name)}</strong><small><code>{item.credential_id}</code> · {item.type}{item.env ? ` · .env ${item.env}` : ""}</small><small>{tx("使用它的工具：", "Used by: ")}{(item.used_by || []).join(", ") || "—"}</small></div>
        <span className={`status-pill ${item.configured ? "status-done" : "status-warning"}`}>{item.configured ? `${tx("已配置", "Set")} · ${item.masked}${item.source === "env" ? " · .env" : ""}` : tx("未配置", "Not set")}</span>
        <button type="button" className="secondary-action" onClick={event => { event.stopPropagation(); setModal({ kind: "key", credential: item }); }}>{item.configured ? tx("更换", "Replace") : tx("填写", "Add value")}</button></div>) : <div className="settings-info">{tx("还没有凭据。", "No credentials yet.")}</div>)}
      {tab === "capabilities" && <>{<p className="tool-hint">{tx("Capability 决定 Agent 能做哪类事，并带上对应的工具组。状态由工具组自动算出；分配在 Agent 页面。", "A Capability says what kind of work an Agent may do and brings the matching tool groups. Its status comes from those groups; assign it on the Agents page.")}</p>}
        {catalog.capabilities.map(item => <div className="tool-list-row" key={item.capability_id}>
          <div className="tool-list-main"><strong>{tx(item.name_zh || item.name, item.name)}</strong><small>{tx(item.description_zh || item.description, item.description)}</small>
            <small>{tx("工具组：", "Tool groups: ")}{item.tool_groups.map(id => catalog.builtin.find(group => group.group_id === id)?.name || id).join(", ")} · {tx("风险", "Risk")} {RISK()[item.risk_level] || item.risk_level} · {item.agents.length ? item.agents.join(", ") : tx("还没有 Agent", "no Agent yet")}</small>
            {item.status === "needs_setup" && <small className="tool-problem-line">{item.problems.join(" ")}</small>}</div>
          <StatusPill status={item.status} /></div>)}</>}
      {tab === "system" && <>{<p className="tool-hint">{tx("Main Agent 管理项目流程用的工具，是系统的一部分，只能查看。", "Tools the Main Agent uses to run the project workflow. They are part of the system and read only.")}</p>}
        {catalog.system.map(item => <div className="tool-list-row" key={item.name}><div className="tool-list-main"><strong><code>{item.name}</code></strong><small>{item.description}</small></div></div>)}</>}
    </section>}
    <p className="prototype-note">{tx(`每轮最多额外给模型 ${catalog?.optional_tool_limit ?? 8} 个按场景挑选的工具；Task 需要的工具不受这个限制。`, `Each turn the model gets at most ${catalog?.optional_tool_limit ?? 8} extra tools picked by scene; tools a Task needs are not limited.`)}</p>
    {modal?.kind === "group" && <GroupModal group={modal.group} catalog={catalog} request={request} initialTab={modal.tab} onClose={() => setModal(null)} onSaved={saved} />}
    {modal?.kind === "api" && <ApiToolModal tool={modal.tool} catalog={catalog} request={request} onClose={() => setModal(null)} onSaved={saved} />}
    {modal?.kind === "key" && <KeyModal credential={modal.credential} request={request} onClose={() => setModal(null)} onSaved={saved} />}
  </div>;
}
