import { useCallback, useEffect, useRef, useState } from "react";

const API = "http://127.0.0.1:8000/api";
const DEFAULT_CATEGORIES = ["Project", "Chat"];
const DEFAULT_CHAT_CATEGORY = "Chat";
const LAST_CHAT_KEY = "localAgent.lastChatId";

function readLastChatId() {
  try { return window.localStorage.getItem(LAST_CHAT_KEY); } catch { return null; }
}
function rememberLastChatId(chatId) {
  try { if (chatId) window.localStorage.setItem(LAST_CHAT_KEY, chatId); } catch { /* storage unavailable */ }
}
// The chat with the most recent message (falls back to updated_at).
function mostRecentChat(chats) {
  const stamp = (chat) => (chat.messages || []).reduce((latest, item) => (item.created_at && item.created_at > latest ? item.created_at : latest), chat.updated_at || "");
  return [...chats].sort((a, b) => stamp(b).localeCompare(stamp(a)))[0] || null;
}

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(`${API}${path}`, options);
  } catch (error) {
    if (error instanceof TypeError) {
      throw new Error(`无法连接 LocalAgent 后端（${API}）。请确认后端服务正在运行，并检查端口 8000。原始错误：${error.message}`);
    }
    throw error;
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `请求失败（HTTP ${response.status}）`);
  return data;
}

function renderInlineMarkdown(text, keyPrefix = "md") {
  const normalized = String(text ?? "").replace(/\\([*_`])/g, "$1");
  const tokenPattern = /(\*\*[^*]+\*\*|__[^_]+__|`[^`]+`|\*[^*]+\*|_[^_]+_|\[[^\]]+\]\([^)]+\))/g;
  const parts = normalized.split(tokenPattern);
  return parts.map((part, index) => {
    if (!part) return null;
    if ((part.startsWith("**") && part.endsWith("**")) || (part.startsWith("__") && part.endsWith("__"))) return <strong key={`${keyPrefix}-${index}`}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`")) return <code key={`${keyPrefix}-${index}`}>{part.slice(1, -1)}</code>;
    if ((part.startsWith("*") && part.endsWith("*")) || (part.startsWith("_") && part.endsWith("_"))) return <em key={`${keyPrefix}-${index}`}>{part.slice(1, -1)}</em>;
    const link = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
    if (link) return <a key={`${keyPrefix}-${index}`} href={link[2]} target="_blank" rel="noreferrer">{link[1]}</a>;
    return part;
  });
}

function MarkdownContent({ content }) {
  const source = String(content ?? "").replace(/\r\n/g, "\n");
  const lines = source.split("\n");
  const blocks = [];
  let paragraph = [];
  let list = [];
  let code = [];
  let inCode = false;
  const flushParagraph = () => {
    if (paragraph.length) { blocks.push(<p key={`p-${blocks.length}`}>{renderInlineMarkdown(paragraph.join(" "), `p-${blocks.length}`)}</p>); paragraph = []; }
  };
  const flushList = () => {
    if (list.length) { blocks.push(<ul key={`ul-${blocks.length}`}>{list.map((item, index) => <li key={index}>{renderInlineMarkdown(item, `li-${blocks.length}-${index}`)}</li>)}</ul>); list = []; }
  };
  lines.forEach((line, index) => {
    if (line.trim().startsWith("```")) {
      flushParagraph(); flushList();
      if (inCode) { blocks.push(<pre key={`code-${blocks.length}`}><code>{code.join("\n")}</code></pre>); code = []; inCode = false; }
      else inCode = true;
      return;
    }
    if (inCode) { code.push(line); return; }
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    const bullet = line.match(/^\s*[-*+]\s+(.+)$/);
    const numbered = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (heading) {
      flushParagraph(); flushList();
      const level = Math.min(heading[1].length, 4);
      const Heading = `h${level}`;
      blocks.push(<Heading key={`h-${index}`}>{renderInlineMarkdown(heading[2], `h-${index}`)}</Heading>);
    } else if (bullet || numbered) {
      flushParagraph(); list.push((bullet || numbered)[1]);
    } else if (!line.trim()) {
      flushParagraph(); flushList();
    } else {
      flushList(); paragraph.push(line.trim());
    }
  });
  flushParagraph(); flushList();
  if (inCode) blocks.push(<pre key="code-open"><code>{code.join("\n")}</code></pre>);
  return <div className="markdown-content">{blocks}</div>;
}

async function recoverChatTurn(chatId, requestId, onRecoveredChat) {
  // SSE is a transport, not the source of truth. The backend persists accepted
  // turns; poll their durable state if the browser stream closes before `done`.
  for (let attempt = 0; attempt < 60; attempt += 1) {
    const response = await fetch(`${API}/chats/${chatId}/turns/${encodeURIComponent(requestId)}`, {
      headers: { "Accept": "application/json" },
    });
    if (response.ok) {
      const state = await response.json();
      if (state.status === "completed") {
        if (state.chat && onRecoveredChat) onRecoveredChat(state.chat);
        return state.result || { type: "done", chat: state.chat };
      }
      if (state.status === "failed") {
        throw new Error("后台任务执行失败。请查看后端日志或重新发送消息。");
      }
    } else if (response.status !== 404) {
      throw new Error(`无法恢复消息状态（HTTP ${response.status}）。`);
    }
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  throw new Error("流式连接中断，后台任务状态仍未确认。请刷新 Chat 查看是否已保存结果。");
}

async function consumeSSE(response, onDelta, recover) {
  if (!response.ok) {
    const errData = await response.json().catch(() => ({}));
    throw new Error(errData.detail || `流式请求失败（HTTP ${response.status}）`);
  }
  if (!response.body) throw new Error("当前浏览器不支持流式响应。");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let completed = false;
  let result = null;
  const handle = (raw) => {
    let eventType = "message";
    const dataLines = [];
    raw.split("\n").forEach(line => {
      if (line.startsWith("event:")) eventType = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
    });
    if (!dataLines.length) return;
    const payload = JSON.parse(dataLines.join("\n"));
    if (eventType === "delta" || payload.type === "delta") onDelta(payload.content || "");
    else if (eventType === "done" || payload.type === "done") { completed = true; result = payload; }
    else if (eventType === "error" || payload.type === "error") throw new Error(payload.message || "Main Agent 流式响应失败。");
  };
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    let boundary;
    while ((boundary = buffer.indexOf("\n\n")) >= 0) {
      const raw = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      handle(raw);
    }
  }
  buffer += decoder.decode().replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  let finalBoundary;
  while ((finalBoundary = buffer.indexOf("\n\n")) >= 0) {
    handle(buffer.slice(0, finalBoundary));
    buffer = buffer.slice(finalBoundary + 2);
  }
  if (buffer.trim()) handle(buffer);
  if (!completed) {
    if (recover) {
      const recovered = await recover();
      if (recovered) return recovered;
    }
    throw new Error("流式连接提前结束，已显示的部分内容保留。");
  }
  return result;
}

function formatActivity(action) {
  if (typeof action !== "string") return "已执行一项项目操作";
  if (action.startsWith("list_project_files:")) return "已检查项目目录";
  if (action.startsWith("read_project_file:")) return "已读取项目文件";
  if (action.startsWith("write_project_file:")) return "已写入项目文件";
  if (action.startsWith("replace_project_text:")) return "已修改项目文件";
  return action;
}

function displayProposalValue(value) {
  if (value === null || value === undefined || value === "") return "Not specified";
  if (Array.isArray(value)) return value.length ? value.map((item, index) => <li key={index}>{typeof item === "object" ? displayProposalValue(item) : String(item)}</li>) : <span>Not specified</span>;
  if (typeof value === "object") {
    const entries = Object.entries(value);
    return entries.length ? <ul>{entries.map(([key, item]) => <li key={key}><strong>{key.replaceAll("_", " ")}: </strong>{typeof item === "object" ? displayProposalValue(item) : String(item)}</li>)}</ul> : <span>Not specified</span>;
  }
  return String(value);
}

function InitiationPackageCard({ confirmation, actions, busy, onAction }) {
  const action = actions.find((item) => ["initiation.validate", "initiation.submit", "initiation.approve"].includes(item.type));
  const packageData = confirmation || {};
  const scope = packageData.scope || {};
  const readiness = packageData.readiness || {};
  const plan = packageData.project_plan || {};
  const resources = packageData.resource_analysis || {};
  const team = packageData.team_plan || {};
  const listCount = (value) => Array.isArray(value) ? value.length : 0;
  const actionLabel = action?.type === "initiation.validate" ? "验证立项方案完整性" : action?.type === "initiation.approve" ? "确认完整方案并正式立项" : "提交完整立项方案，进入一次性审批";
  return (
    <section className="initiation-package-card" aria-label="Project Initiation Package">
      <header className="initiation-package-header">
        <div><span className="proposal-confirmation-kicker">{packageData.status === "pending_approval" ? "PRODUCT OWNER REVIEW" : packageData.status === "ready_for_approval" ? "READY FOR SUBMISSION" : "INITIATION PACKAGE DRAFT"}</span><h3>项目立项方案</h3></div>
        <span className={`initiation-package-status ${packageData.status === "pending_approval" ? "pending" : packageData.status === "ready_for_approval" ? "ready" : "draft"}`}>{packageData.status || "draft"}</span>
      </header>
      <h4>{packageData.title || packageData.summary || "Project Initiation Package"}</h4>
      <div className="proposal-confirmation-meta"><span>Proposal ID: {packageData.proposal_id}</span><span>Package: V{packageData.package_version || "—"}</span></div>
      {packageData.objective && <div className="initiation-package-summary">{packageData.objective}</div>}
      <div className="initiation-package-grid">
        {[ ["Business Scope", scope.business], ["Data Scope", scope.data], ["Technical Scope", scope.technical] ].map(([label, value]) => (
          <div className="initiation-package-tile" key={label}><strong>{label}</strong><span>{value ? "已纳入立项包" : "缺少内容"}</span></div>
        ))}
      </div>
      <div className="initiation-package-detail"><strong>Business Scope</strong><div>{displayProposalValue(scope.business)}</div></div>
      <div className="initiation-package-detail"><strong>Data Scope</strong><div>{displayProposalValue(scope.data)}</div></div>
      <div className="initiation-package-detail"><strong>Technical Scope</strong><div>{displayProposalValue(scope.technical)}</div></div>
      <div className="initiation-package-detail"><strong>Readiness Evidence</strong><div>{displayProposalValue(readiness.items || [])}</div></div>
      <div className="initiation-package-detail"><strong>Project Plan</strong><div>{displayProposalValue(plan)}</div></div>
      <div className="initiation-package-detail"><strong>Resource Analysis & Proposed Team</strong><div>{displayProposalValue({ resource_analysis: resources, team_plan: team })}</div></div>
      <div className="initiation-package-detail"><strong>Deliverables & Risks</strong><div>{displayProposalValue({ deliverables: packageData.deliverables || [], risks: packageData.risks || [] })}</div></div>
      <div className="initiation-package-metrics">
        <div><strong>Readiness</strong><span>{readiness.status || "unknown"}</span></div>
        <div><strong>Tasks</strong><span>{listCount(plan.tasks)}</span></div>
        <div><strong>Milestones</strong><span>{listCount(plan.milestones)}</span></div>
        <div><strong>Proposed Agents</strong><span>{listCount(team.members || resources.required_agents)}</span></div>
        <div><strong>Deliverables</strong><span>{listCount(packageData.deliverables)}</span></div>
        <div><strong>Risks</strong><span>{listCount(packageData.risks)}</span></div>
      </div>
      {Array.isArray(readiness.blocking_items) && readiness.blocking_items.length > 0 && <div className="initiation-package-blockers"><strong>Readiness Blockers</strong><ul>{readiness.blocking_items.map((item, index) => <li key={index}>{typeof item === "string" ? item : JSON.stringify(item)}</li>)}</ul></div>}
      {packageData.validation?.valid === false && Array.isArray(packageData.validation.errors) && <div className="initiation-package-blockers"><strong>Backend Validation Issues</strong><ul>{packageData.validation.errors.map((item, index) => <li key={index}>{item}</li>)}</ul></div>}
      {Array.isArray(packageData.acceptance_criteria) && packageData.acceptance_criteria.length > 0 && <div className="initiation-package-detail"><strong>验收标准</strong><ul>{packageData.acceptance_criteria.map((item, index) => <li key={index}>{typeof item === "string" ? item : JSON.stringify(item)}</li>)}</ul></div>}
      <footer className="proposal-confirmation-footer">
        <p>{action?.type === "initiation.approve" ? "这是完整立项方案的一次性审批。批准后创建正式 Project 和不可变 Baseline；不会自动授权开始执行。" : packageData.status === "pending_approval" ? "完整立项方案已提交，等待 Product Owner 对当前版本作出一次性决策。" : packageData.status === "ready_for_approval" ? "后端已验证该版本。仍需提交审批并由 Product Owner 作出决定；此状态不代表已批准。" : packageData.status === "changes_requested" ? "该版本已被要求修改。请在聊天框告诉 Main Agent 需要调整的内容，Main Agent 会保留旧版本并生成新的 Package Version。" : "这是立项方案草稿。草稿保存不代表 Readiness 已通过；需要完成后端验证后才能提交审批。"}</p>
        {action && <div className="proposal-confirmation-actions">
          {action.type === "initiation.approve" && <button type="button" disabled={busy} className="chat-action-button" onClick={() => onAction({ ...action, type: "initiation.request_changes" })}>要求修改</button>}
          <button type="button" disabled={busy} className="chat-action-button primary" onClick={() => onAction(action)}>{actionLabel}</button>
        </div>}
      </footer>
    </section>
  );
}

function ProposalConfirmationCard({ confirmation, actions, busy, onAction }) {
  const approveAction = actions.find((action) => action.type === "proposal.formal_approve");
  const teamAction = actions.find((action) => action.type === "proposal.team_plan");
  return (
    <section className="proposal-confirmation-card" aria-label="Proposal confirmation content">
      <header className="proposal-confirmation-header">
        <div><span className="proposal-confirmation-kicker">PROPOSAL DRAFT REVIEW</span><h3>项目提案草稿</h3></div>
        <span className="proposal-confirmation-status">{confirmation.status || "draft"}</span>
      </header>
      <h4>{confirmation.title || "Untitled Proposal"}</h4>
      <div className="proposal-confirmation-meta"><span>Proposal ID: {confirmation.proposal_id}</span><span>内容快照：{confirmation.updated_at || "—"}</span></div>
      <div className="proposal-confirmation-section"><strong>1. 项目目标</strong><div>{displayProposalValue(confirmation.objective)}</div></div>
      <div className="proposal-confirmation-section"><strong>2. 项目范围</strong><div>{displayProposalValue(confirmation.scope)}</div></div>
      <div className="proposal-confirmation-section"><strong>3. 交付成果</strong><div>{displayProposalValue(confirmation.deliverables)}</div></div>
      <div className="proposal-confirmation-section"><strong>4. 里程碑</strong><div>{displayProposalValue(confirmation.milestones)}</div></div>
      <div className="proposal-confirmation-section"><strong>5. 时间计划</strong><div>{displayProposalValue(confirmation.timeline)}</div></div>
      <div className="proposal-confirmation-section"><strong>6. 风险</strong><div>{displayProposalValue(confirmation.risks)}</div></div>
      <div className="proposal-confirmation-section"><strong>7. 假设与约束</strong><div>{displayProposalValue(confirmation.assumptions)}</div></div>
      <footer className="proposal-confirmation-footer">
        <p>这是立项准备阶段的 Proposal 草稿，不是正式立项审批。请继续在聊天框中完善 Scope、Readiness、Plan 和 Team/Resources，最终统一提交一个完整立项方案。</p>
        <div className="proposal-confirmation-actions">
          {teamAction && <button type="button" disabled={busy} className="chat-action-button" onClick={() => onAction(teamAction)}>Start Team Planning</button>}
          {approveAction && <button type="button" disabled={busy} className="chat-action-button primary" onClick={() => onAction(approveAction)}>确认以上提案并正式立项</button>}
        </div>
      </footer>
    </section>
  );
}

// Reveal a Project's deliverables folder (or whole workspace) in Finder/Explorer.
async function openProjectFolder(action, setError) {
  try {
    const result = await request(`/v1/projects/${action.project_id}/open-folder`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target: action.target || "artifacts" })
    });
    if (!result.opened) setError(`无法自动打开文件夹，请手动打开：${result.path}`);
  } catch (err) {
    setError(`无法打开文件夹：${err.message}`);
  }
}

// Resume a paused Project from the chat notice button (no model round-trip).
async function resumeProjectFromChat(action, chatId, setError) {
  try {
    await request(`/v1/projects/${action.project_id}/resume-from-chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ conversation_id: chatId || null })
    });
  } catch (err) {
    setError(`无法继续执行：${err.message}`);
  }
}

function App() {
  const [activeSection, setActiveSection] = useState("chat");
  const [appVersion, setAppVersion] = useState("");
  const [projectBreadcrumb, setProjectBreadcrumb] = useState(null);
  const [projectBackSignal, setProjectBackSignal] = useState(0);
  const [chats, setChats] = useState([]);
  const [categories, setCategories] = useState(DEFAULT_CATEGORIES);
  const [chatProjects, setChatProjects] = useState([]);
  const [activeChatId, setActiveChatId] = useState(null);
  const [files, setFiles] = useState([]);
  const [workspace, setWorkspace] = useState("AgentWorkspace");
  const [models, setModels] = useState([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [modelsError, setModelsError] = useState("");
  const [mainRuntimeConfig, setMainRuntimeConfig] = useState(null);
  const [projectSettings, setProjectSettings] = useState(null);
  const [projectPathDraft, setProjectPathDraft] = useState("");
  const [searchReady, setSearchReady] = useState(false);
  const [message, setMessage] = useState("");
  const [contextFiles, setContextFiles] = useState([]);
  const [expandedFolders, setExpandedFolders] = useState({ "": true });
  const [selectedFolder, setSelectedFolder] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [showContext, setShowContext] = useState(false);
  const [compacting, setCompacting] = useState(false);
  const [compactionResult, setCompactionResult] = useState(null);
  const [dragTarget, setDragTarget] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("全部对话");
  const [expandedChatCategories, setExpandedChatCategories] = useState({});
  const [expandedChatProjects, setExpandedChatProjects] = useState({});
  const fileInputRef = useRef(null); // Workspace file manager upload
  const chatFileInputRef = useRef(null); // Chat attachment upload
  const conversationAreaRef = useRef(null);
  const composerTextareaRef = useRef(null);
  const [showScrollBottom, setShowScrollBottom] = useState(false);
  const activeChat = chats.find((chat) => chat.id === activeChatId) || null;
  useEffect(() => { rememberLastChatId(activeChatId); }, [activeChatId]);
  const latestAssistantMessage = [...(activeChat?.messages || [])].reverse().find(item => item.role === "assistant" && !item.tool_calls?.length) || null;

  const refreshChats = useCallback(async (preferredId) => {
    const data = await request("/chats");
    setChats(data);
    const nextId = preferredId || activeChatId;
    if (nextId && data.some((chat) => chat.id === nextId)) setActiveChatId(nextId);
    else if (data.length && !activeChatId) {
      // Open the chat the user used last: remembered locally, else the latest message.
      const remembered = readLastChatId();
      setActiveChatId(remembered && data.some((chat) => chat.id === remembered) ? remembered : (mostRecentChat(data)?.id || data[0].id));
    }
  }, [activeChatId]);

  // Background project execution writes its outcome into the bound Chat after the
  // chat turn has ended; poll a cheap revision marker and reload only on change.
  const activeChatProjectId = activeChat?.project_id || null;
  const activeChatLastSequence = Math.max(0, ...(activeChat?.messages || []).map(item => Number(item.sequence) || 0));
  useEffect(() => {
    if (!activeChatId || !activeChatProjectId || busy) return undefined;
    let cancelled = false;
    const check = async () => {
      if (document.visibilityState !== "visible") return;
      try {
        const revision = await request(`/chats/${activeChatId}/revision`);
        if (!cancelled && revision.last_sequence > activeChatLastSequence) await refreshChats(activeChatId);
      } catch { /* transient; try again on the next tick */ }
    };
    const timer = window.setInterval(check, 8000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [activeChatId, activeChatProjectId, activeChatLastSequence, busy, refreshChats]);

  const compactActiveChat = useCallback(async () => {
    if (!activeChatId || compacting) return;
    setCompacting(true);
    setCompactionResult(null);
    setError("");
    try {
      const result = await request(`/chats/${activeChatId}/compact`, { method: "POST" });
      setCompactionResult(result);
      await refreshChats(activeChatId);
    } catch (err) {
      setError(`Compaction failed: ${err.message}`);
    } finally {
      setCompacting(false);
    }
  }, [activeChatId, compacting, refreshChats]);

  const refreshFiles = useCallback(async () => {
    const data = await request("/files");
    setFiles(data.children || []);
    setWorkspace(data.workspace);
  }, []);

  const refreshModels = useCallback(async () => {
    setModelsLoading(true);
    setModelsError("");
    try {
      const modelData = await request("/models");
      const installedModels = Array.isArray(modelData.models) ? modelData.models : [];
      setModels(installedModels);
      if (!installedModels.length) {
        setModelsError("Ollama is reachable, but it returned no installed models. Run `ollama list` and check the Ollama service.");
      } else {
        setModelsError("");
      }
    } catch (err) {
      setModels([]);
      setModelsError(`Could not load installed Ollama models: ${err.message}. Check that Ollama is running and OLLAMA_BASE_URL points to the correct local service.`);
    } finally {
      setModelsLoading(false);
    }
  }, []);

  useEffect(() => {
    const closeDetailsMenus = (event) => {
      document.querySelectorAll("details[open]").forEach((details) => {
        const clickedInside = details.contains(event.target);
        const clickedSummary = event.target.closest?.("summary") && details.contains(event.target.closest("summary"));
        const clickedFormControl = event.target.closest?.("select, option");
        if (!clickedInside || (clickedInside && !clickedSummary && !clickedFormControl && event.target.closest?.("button"))) {
          details.open = false;
        }
      });
    };
    const closeAfterSelection = (event) => {
      const details = event.target.closest?.("details");
      if (details && event.target.closest?.("select")) details.open = false;
    };
    document.addEventListener("click", closeDetailsMenus, true);
    document.addEventListener("change", closeAfterSelection);
    return () => {
      document.removeEventListener("click", closeDetailsMenus, true);
      document.removeEventListener("change", closeAfterSelection);
    };
  }, []);

  useEffect(() => {
    // Model discovery is deliberately independent from the other startup requests.
    // A failure loading chats/files/settings must not prevent the model selector from populating.
    refreshModels();
    request("/ollama-runtime-config").then(setMainRuntimeConfig).catch(() => setMainRuntimeConfig(null));
    request("/v1/projects").then(data => setChatProjects(Array.isArray(data) ? data : [])).catch(() => setChatProjects([]));
    Promise.all([refreshChats(), refreshFiles(), request("/status"), request("/categories"), request("/project")])
      .then(([, , status, loadedCategories, loadedProject]) => {
        setSearchReady(status.search_ready === "true");
        setAppVersion(status.version || "");
        setCategories(loadedCategories);
        setProjectSettings(loadedProject);
        setProjectPathDraft(loadedProject.project_root);
      })
      .catch((err) => setError(err.message));
    // Initial load only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const handleShortcut = (event) => {
      if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
      if (event.key === "ArrowDown") {
        event.preventDefault();
        const area = conversationAreaRef.current;
        area?.scrollTo({ top: area.scrollHeight, behavior: "smooth" });
      } else if (event.key === "Enter") {
        // Cmd/Ctrl+Enter focuses the composer. Ignore IME composition.
        if (event.isComposing) return;
        event.preventDefault();
        composerTextareaRef.current?.focus();
      }
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, []);

  useEffect(() => {
    const area = conversationAreaRef.current;
    if (area && (busy || activeChat?.messages?.length)) {
      const nearBottom = area.scrollHeight - area.scrollTop - area.clientHeight < 260;
      const newlySelectedConversation = area.scrollTop < 5;
      if (nearBottom || newlySelectedConversation) {
        area.scrollTo({ top: area.scrollHeight, behavior: "smooth" });
        setShowScrollBottom(false);
      }
    }
  }, [activeChatId, activeChat?.messages?.length, busy]);


  const knownCategories = ["Project", ...new Set([...categories.filter(item => item !== "Project"), ...chats.filter(chat => !chat.project_id).map((chat) => chat.category || "未分类")])];
  const recentMessages = activeChat?.messages?.slice(-12) || [];
  // Lightweight live estimate for the unsent composer text. It is explicitly an estimate;
  // the backend/model usage remains authoritative after the request is sent.
  const draftTokensEstimate = message ? Math.max(1, Math.ceil(message.length / 2.6)) : 0;
  useEffect(() => {
    if (activeSection === "chat") {
      request("/ollama-runtime-config").then(setMainRuntimeConfig).catch(() => {});
      request("/v1/projects").then(data => setChatProjects(Array.isArray(data) ? data : [])).catch(() => {});
    }
  }, [activeSection]);
  const configuredBudget = Number(mainRuntimeConfig?.config?.application_budget_tokens || 28672);
  const configuredReserve = Number(mainRuntimeConfig?.config?.output_reserve_tokens || 4096);
  const lastContextReport = activeChat?.last_context_report || null;
  const lastReportMatchesMainModel = Boolean(
    lastContextReport?.model &&
    mainRuntimeConfig?.config?.model &&
    lastContextReport.model === mainRuntimeConfig.config.model
  );
  const contextCategories = lastContextReport?.context_categories || {};
  const categoryEstimate = [
    contextCategories.system_context_tokens,
    contextCategories.project_context_tokens,
    contextCategories.current_chat_context_tokens ?? contextCategories.dynamic_context_tokens,
    contextCategories.retrieved_context_tokens,
  ].reduce((total, value) => total + Math.max(0, Number(value) || 0), 0);
  const reportEstimate = Number(lastContextReport?.estimated_request_tokens);
  // A report from a previous model must not override the current model's budget,
  // but its visible category breakdown remains a valid initial estimate when no
  // matching report exists yet. This keeps the headline, progress and breakdown
  // consistent on first opening of the Context panel.
  const currentRequestEstimate = lastReportMatchesMainModel
    ? (Number.isFinite(reportEstimate) && reportEstimate > 0 ? reportEstimate : categoryEstimate)
    : categoryEstimate;
  const contextBudgetDisplay = lastReportMatchesMainModel
    ? Number(lastContextReport?.available_input_budget_tokens) || configuredBudget
    : configuredBudget;
  const projectedContextTokens = Math.max(0, currentRequestEstimate + draftTokensEstimate);
  const projectedContextPercent = Math.min(100, Math.round(projectedContextTokens / Math.max(1, contextBudgetDisplay) * 100));

  async function updateProjectSettings(changes) {
    try {
      const updated = await request("/project", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(changes),
      });
      setProjectSettings(updated);
      setProjectPathDraft(updated.project_root);
      setNotice("项目权限已更新");
      window.setTimeout(() => setNotice(""), 1800);
    } catch (err) { setError(err.message); }
  }

  async function createChat(category = DEFAULT_CHAT_CATEGORY, projectId = null) {
    setError("");
    try {
      const chat = await request("/chats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category, project_id: projectId }),
      });
      await refreshChats(chat.id);
      setCategoryFilter(category);
      return chat;
    } catch (err) { setError(err.message); return null; }
  }

  async function bindActiveChatToProject(projectId) {
    try {
      let targetChat = activeChat;
      if (!targetChat) {
        targetChat = await request("/chats", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ category: projectId ? "Project" : DEFAULT_CHAT_CATEGORY, project_id: projectId || null }) });
        await refreshChats(targetChat.id);
      } else {
        const updated = await request(`/chats/${targetChat.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ project_id: projectId || null }) });
        if ((updated.project_id || null) !== (projectId || null)) throw new Error("Server did not persist the selected Project binding.");
        await refreshChats(targetChat.id);
        setActiveChatId(targetChat.id);
      }
      if (projectId) {
        setCategoryFilter("Project");
        setNotice(`当前 Chat 已绑定项目：${chatProjects.find(project => project.id === projectId)?.name || "Project"}`);
      } else {
        setNotice("当前 Chat 已解除项目绑定");
      }
      setError("");
    } catch (err) { setError(`无法切换当前 Project：${err.message}`); }
  }

  async function createCategory() {
    const name = window.prompt("新分类名称：");
    if (!name?.trim()) return;
    try {
      const updated = await request("/categories", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name.trim() }),
      });
      setCategories(updated);
      setCategoryFilter(name.trim());
    } catch (err) { setError(err.message); }
  }

  async function renameCategory(oldName) {
    const name = window.prompt("修改分类名称：", oldName);
    if (!name?.trim() || name.trim() === oldName) return;
    try {
      const updated = await request("/categories/rename", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ old_name: oldName, new_name: name.trim() }),
      });
      setCategories(updated);
      if (categoryFilter === oldName) setCategoryFilter(name.trim());
      await refreshChats(activeChatId);
    } catch (err) { setError(err.message); }
  }

  async function deleteCategory(category) {
    const count = chats.filter((chat) => chat.category === category).length;
    const confirmed = window.confirm(`永久删除分类“${category}”？\n\n该操作无法撤销。分类下的 ${count} 条对话会保留，并移动到“未分类”。`);
    if (!confirmed) return;
    try {
      const result = await request(`/categories/${encodeURIComponent(category)}`, { method: "DELETE" });
      setCategories(result.categories || []);
      if (categoryFilter === category) setCategoryFilter("全部对话");
      await refreshChats(activeChatId);
      setNotice("分类已删除，对话已保留");
    } catch (err) { setError(err.message); }
  }

  async function deleteChat(chat) {
    const confirmed = window.confirm(`永久删除对话“${chat.title}”？\n\n该对话及其全部消息将被永久删除，无法恢复。`);
    if (!confirmed) return;
    try {
      await request(`/chats/${chat.id}`, { method: "DELETE" });
      const remaining = chats.filter((item) => item.id !== chat.id);
      setChats(remaining);
      if (activeChatId === chat.id) {
        const nextVisible = remaining.find((item) => categoryFilter === "全部对话" || item.category === categoryFilter);
        setActiveChatId(nextVisible?.id || remaining[0]?.id || null);
      }
      setNotice("对话及其消息已永久删除");
    } catch (err) { setError(err.message); }
  }

  async function toggleChatPin(chat) {
    try {
      await request(`/chats/${chat.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_pinned: !chat.is_pinned }),
      });
      await refreshChats(activeChatId);
    } catch (err) { setError(err.message); }
  }

  async function renameChat(chat) {
    const title = window.prompt("修改对话名称：", chat.title);
    if (!title?.trim() || title.trim() === chat.title) return;
    try {
      await request(`/chats/${chat.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: title.trim() }),
      });
      await refreshChats(chat.id);
    } catch (err) { setError(err.message); }
  }

  async function chooseCategory(chat, category) {
    if (category === "Project") {
      setError("请通过 Move to Project 选择一个正式项目。");
      return;
    }
    try {
      await request(`/chats/${chat.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category, project_id: null }),
      });
      await refreshChats(chat.id);
    } catch (err) { setError(err.message); }
  }

  async function moveChatToProject(chat, projectId) {
    if (!projectId) return;
    try {
      await request(`/chats/${chat.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category: "Project", project_id: projectId }),
      });
      await refreshChats(chat.id);
      setExpandedChatCategories(current => ({ ...current, Project: true }));
      setExpandedChatProjects(current => ({ ...current, [projectId]: true }));
      setNotice(`Chat 已关联到项目：${chatProjects.find(project => project.id === projectId)?.name || "Project"}`);
    } catch (err) { setError(`无法关联 Project：${err.message}`); }
  }

  async function removeChatFromProject(chat) {
    try {
      await request(`/chats/${chat.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category: "Temp", project_id: null }),
      });
      await refreshChats(chat.id);
      setNotice("Chat 已从 Project 解除关联，并移回 Temp。");
    } catch (err) { setError(`无法解除 Project 关联：${err.message}`); }
  }

  async function sendMessage(event, overrideText = null) {
    event?.preventDefault();
    // overrideText: a card button (e.g. quick project Confirm) sends its fixed
    // message through the same streaming turn, leaving the composer untouched.
    const isOverride = typeof overrideText === "string" && overrideText.trim().length > 0;
    if ((!isOverride && !message.trim() && !contextFiles.length) || busy) return;
    const content = isOverride ? overrideText.trim() : (message.trim() || "请分析附件");
    const submittedContextFiles = isOverride ? [] : [...contextFiles];
    if (!isOverride) {
      setMessage("");
      setContextFiles([]);
    }
    setBusy(true);
    setError("");
    setNotice(content.startsWith("/搜索") ? "正在搜索相关资料…" : "Main Agent 正在处理…");
    let targetChat = activeChat;
    const userLocalId = `pending-user-${Date.now()}`;
    const assistantLocalId = `streaming-assistant-${Date.now()}`;
    let streamedText = "";
    try {
      if (!targetChat) {
        targetChat = await request("/chats", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ category: categoryFilter === "全部对话" ? DEFAULT_CHAT_CATEGORY : categoryFilter }),
        });
        setActiveChatId(targetChat.id);
        setChats(current => [targetChat, ...current]);
      }
      const optimisticUser = { role: "user", content, context_files: submittedContextFiles, created_at: new Date().toISOString(), _local_id: userLocalId };
      const streamingAssistant = { role: "assistant", content: "", created_at: new Date().toISOString(), _local_id: assistantLocalId, streaming: true };
      setChats(current => current.map(chat => chat.id === targetChat.id
        ? { ...chat, messages: [...(chat.messages || []), optimisticUser, streamingAssistant] }
        : chat));
      const requestId = globalThis.crypto?.randomUUID?.() || `turn-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      const response = await fetch(`${API}/chats/${targetChat.id}/messages/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "text/event-stream" },
        body: JSON.stringify({ content, context_files: submittedContextFiles, request_id: requestId }),
      });
      const result = await consumeSSE(response, delta => {
        streamedText += delta;
        setChats(current => current.map(chat => chat.id === targetChat.id
          ? { ...chat, messages: (chat.messages || []).map(item => item._local_id === assistantLocalId ? { ...item, content: streamedText } : item) }
          : chat));
      }, () => recoverChatTurn(targetChat.id, requestId, recoveredChat => {
        setChats(current => current.map(chat => chat.id === recoveredChat.id ? recoveredChat : chat));
      }));
      if (result?.chat) setChats(current => current.map(chat => chat.id === result.chat.id ? result.chat : chat));
    } catch (err) {
      setContextFiles(current => [...new Set([...current, ...submittedContextFiles])]);
      setChats(current => current.map(chat => ({ ...chat, messages: (chat.messages || []).map(item =>
        item._local_id === assistantLocalId ? { ...item, streaming: false, failed: true, content: streamedText || "响应中断，尚未收到完整回复。" } : item
      ) })));
      setError(err.message);
    } finally {
      setChats(current => current.map(chat => ({ ...chat, messages: (chat.messages || []).map(item =>
        item._local_id === assistantLocalId ? { ...item, streaming: false } : item
      ) })));
      setBusy(false);
      setNotice("");
    }
  }

  async function executeChatAction(action) {
    if (action.type === "project.open_folder") { await openProjectFolder(action, setError); return; }
    if (action.type === "project.resume") { await resumeProjectFromChat(action, activeChatId, setError); await refreshChats(activeChatId); return; }
    if (!activeChatId || busy) return;
    if (action.type?.startsWith("quick_project.")) {
      await sendMessage(null, action.message);
      return;
    }
    if (action.type === "initiation.request_changes") {
      const comment = window.prompt("请说明需要修改的内容：");
      if (comment === null || !comment.trim()) return;
      action = { ...action, comment: comment.trim() };
    }
    if (action.type === "proposal.formal_approve" || action.type === "initiation.approve") {
      const confirmed = window.confirm(action.type === "initiation.approve"
        ? `确认批准完整 Project Initiation Package 并创建正式 Project？\n\nProposal ID: ${action.proposal_id}\n\n批准后将建立 Scope、Plan 和 Team Plan Baseline，但不会自动授权执行。`
        : `确认正式批准以下提案并创建 Project？\n\n${action.proposal_title || action.proposal_id}\nProposal ID: ${action.proposal_id}\n\n本次批准仅针对卡片展示的内容快照。Execution 不会因此获得授权。`);
      if (!confirmed) return;
    }
    setBusy(true);
    setError("");
    setNotice("正在执行操作…");
    try {
      const data = await request(`/chats/${activeChatId}/actions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: action.type, proposal_id: action.proposal_id, snapshot_hash: action.snapshot_hash || null, comment: action.comment || "" }),
      });
      setChats((current) => current.map((chat) => chat.id === data.chat.id ? data.chat : chat));
      if (data.chat.project_id) setNotice(`Project 已创建：${data.chat.project_id}`);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
      window.setTimeout(() => setNotice(""), 2600);
    }
  }

  async function addFolder(parent = selectedFolder) {
    const name = window.prompt("新文件夹名称：");
    if (!name?.trim()) return;
    const path = parent ? `${parent}/${name.trim()}` : name.trim();
    try {
      await request("/folders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path }),
      });
      setExpandedFolders((state) => ({ ...state, [parent]: true }));
      await refreshFiles();
    } catch (err) { setError(err.message); }
  }

  async function uploadChatAttachments(list) {
    const chosen = Array.from(list || []);
    if (!chosen.length) return;
    setError("");
    setNotice(`正在接收 ${chosen.length} 个附件…`);
    try {
      let targetChat = activeChat;
      if (!targetChat) {
        targetChat = await createChat(DEFAULT_CHAT_CATEGORY);
        if (!targetChat) throw new Error("无法创建 Chat，附件未上传。");
      }
      const uploaded = [];
      const failures = [];
      for (const file of chosen) {
        setNotice(`正在上传：${file.name}`);
        const form = new FormData();
        form.append("file", file, file.name);
        try {
          const result = await request(`/chats/${targetChat.id}/attachments`, { method: "POST", body: form });
          uploaded.push(result);
        } catch (err) {
          failures.push(`${file.name}: ${err.message}`);
        }
      }
      if (uploaded.length) {
        const eligible = uploaded.filter(item => item.context_eligible);
        setContextFiles(current => [...new Set([...current, ...eligible.map(item => item.path)])]);
        const unsupported = uploaded.filter(item => !item.context_eligible);
        setNotice(`已收到 ${uploaded.length} 个附件并登记到全局资源库；${eligible.length} 个可加入本轮文本上下文${unsupported.length ? `；${unsupported.length} 个已保存，但当前文本上下文不支持其格式` : ""}`);
        await refreshFiles();
      }
      if (failures.length) setError(`部分附件上传失败：${failures.join("；")}`);
      if (!uploaded.length && failures.length) setNotice("");
    } catch (err) {
      setError(err.message);
      setNotice("");
    }
  }

  async function uploadFiles(list, folder = selectedFolder) {
    const chosen = Array.from(list || []);
    if (!chosen.length) return;
    try {
      const results = [];
      for (const file of chosen) {
        const form = new FormData();
        form.append("folder", folder);
        form.append("file", file);
        results.push(await request("/files/upload", { method: "POST", body: form }));
      }
      const registered = results.filter(item => item.resource_id && item.resource_status === "inspected").length;
      const unsupported = results.filter(item => item.resource_status === "unsupported").length;
      const failed = results.filter(item => item.resource_status === "failed" || item.resource_status === "registration_failed").length;
      setNotice(`已接收 ${results.length} 个文件；${registered} 个资源已检查并登记${unsupported ? `；${unsupported} 个格式暂不支持数据检查` : ""}${failed ? `；${failed} 个检查/登记失败` : ""}`);
      await refreshFiles();
      window.setTimeout(() => setNotice(""), 2200);
    } catch (err) { setError(err.message); }
  }

  async function moveItem(source, destination) {
    if (source === destination || destination.startsWith(`${source}/`)) return;
    const itemName = source.split("/").pop();
    if (!window.confirm(`将“${itemName}”移动到“${destination || "工作区根目录"}”？`)) return;
    try {
      await request("/files/move", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source, destination_folder: destination }),
      });
      setContextFiles((selected) => selected.filter((path) => path !== source));
      await refreshFiles();
    } catch (err) { setError(err.message); }
  }

  async function copyFile(entry) {
    const destination = window.prompt("Copy to workspace folder (use . for the workspace root):", selectedFolder || ".");
    if (destination === null) return;
    try {
      await request("/files/copy", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ source: entry.path, destination_folder: destination.trim() || "." }) });
      await refreshFiles();
      setNotice(`Copied ${entry.name}.`);
    } catch (err) { setError(err.message); }
  }

  async function deleteFile(entry) {
    if (!window.confirm(`Permanently delete ${entry.path}? This cannot be undone.`)) return;
    try {
      await request(`/files?path=${encodeURIComponent(entry.path)}`, { method: "DELETE" });
      setContextFiles((selected) => selected.filter((path) => path !== entry.path && !path.startsWith(`${entry.path}/`)));
      await refreshFiles();
      setNotice(`Deleted ${entry.name}.`);
    } catch (err) { setError(err.message); }
  }

  async function renameFile(entry) {
    const name = window.prompt("修改名称：", entry.name);
    if (!name?.trim() || name.trim() === entry.name) return;
    try {
      await request("/files/rename", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source: entry.path, new_name: name.trim() }),
      });
      const parent = entry.path.includes("/") ? `${entry.path.slice(0, entry.path.lastIndexOf("/") + 1)}` : "";
      const renamedPath = `${parent}${name.trim()}`;
      setContextFiles((selected) => selected.map((path) => path === entry.path || path.startsWith(`${entry.path}/`)
        ? `${renamedPath}${path.slice(entry.path.length)}`
        : path));
      setSelectedFolder((selected) => selected === entry.path || selected.startsWith(`${entry.path}/`)
        ? `${renamedPath}${selected.slice(entry.path.length)}`
        : selected);
      await refreshFiles();
    } catch (err) { setError(err.message); }
  }

  function toggleContext(path) {
    setContextFiles((selected) => selected.includes(path)
      ? selected.filter((item) => item !== path)
      : [...selected, path]);
  }

  function addToolPrefix(prefix) {
    setMessage((value) => value ? `${prefix} ${value}` : `${prefix} `);
  }

  function renderTree(entries, parent = "", depth = 0) {
    return entries.map((entry) => {
      const isFolder = entry.kind === "folder";
      const expanded = expandedFolders[entry.path] ?? false;
      return (
        <div key={entry.path}>
          <div
            className={`file-row ${selectedFolder === entry.path && isFolder ? "folder-selected" : ""} ${dragTarget === entry.path ? "drop-target" : ""}`}
            style={{ paddingLeft: `${8 + depth * 14}px` }}
            draggable={!isFolder}
            onClick={() => isFolder ? (setSelectedFolder(entry.path), setExpandedFolders((s) => ({ ...s, [entry.path]: !expanded }))) : toggleContext(entry.path)}
            onDragStart={(event) => {
              if (!isFolder) event.dataTransfer.setData("application/x-agent-path", entry.path);
              else event.preventDefault();
            }}
            onDragOver={(event) => { event.preventDefault(); event.stopPropagation(); setDragTarget(entry.path); }}
            onDragLeave={() => setDragTarget("")}
            onDrop={(event) => {
              event.preventDefault();
              event.stopPropagation();
              setDragTarget("");
              if (event.dataTransfer.files?.length) uploadFiles(event.dataTransfer.files, isFolder ? entry.path : parent);
              else {
                const source = event.dataTransfer.getData("application/x-agent-path");
                if (source && isFolder) moveItem(source, entry.path);
              }
            }}
          >
            <span className="tree-caret" onClick={(event) => { event.stopPropagation(); if (isFolder) setExpandedFolders((s) => ({ ...s, [entry.path]: !expanded })); }}>
              {isFolder ? (expanded ? "⌄" : "›") : ""}
            </span>
            <span className={`file-icon ${isFolder ? "folder-icon" : ""}`}>{isFolder ? "▰" : fileGlyph(entry.extension)}</span>
            <span className="file-name" title={entry.name}>{entry.name}</span>
            <button className="row-action" title={`重命名 ${entry.name}`} onClick={(event) => { event.stopPropagation(); renameFile(entry); }}>✎</button>
            <button className="row-action" title={`复制 ${entry.name}`} onClick={(event) => { event.stopPropagation(); copyFile(entry); }}>⧉</button>
            <button className="row-action danger-action" title={`删除 ${entry.name}`} onClick={(event) => { event.stopPropagation(); deleteFile(entry); }}>×</button>
            {!isFolder && <input aria-label={`将 ${entry.name} 加入上下文`} type="checkbox" checked={contextFiles.includes(entry.path)} onClick={(e) => e.stopPropagation()} onChange={() => toggleContext(entry.path)} />}
          </div>
          {isFolder && expanded && renderTree(entry.children || [], entry.path, depth + 1)}
        </div>
      );
    });
  }

  return (
    <div className={`app-shell ${activeSection === "chat" ? "chat-layout" : ""}`}>
      <input ref={fileInputRef} type="file" multiple hidden onChange={(event) => { uploadFiles(event.target.files); event.target.value = ""; }} />
      <input ref={chatFileInputRef} type="file" multiple hidden onChange={(event) => { uploadChatAttachments(event.target.files); event.target.value = ""; }} />
      <nav className="primary-nav">
        <div className="primary-brand"><div className="primary-brand-mark">LA</div><strong>Local Agent</strong></div>
        <div className="primary-nav-group">
          <button className={`primary-nav-item ${activeSection === "chat" ? "active" : ""}`} onClick={() => setActiveSection("chat")}><span>▤</span><b>Chat & Inquiry</b></button>
          <button className={`primary-nav-item ${activeSection === "dashboard" ? "active" : ""}`} onClick={() => setActiveSection("dashboard")}><span>▦</span><b>Projects</b></button>
          <button className={`primary-nav-item ${activeSection === "workspace" ? "active" : ""}`} onClick={() => setActiveSection("workspace")}><span>▰</span><b>Workspace</b></button>
          <button className={`primary-nav-item ${activeSection === "agents" ? "active" : ""}`} onClick={() => setActiveSection("agents")}><span>◈</span><b>Agents</b></button>
          <button className={`primary-nav-item ${activeSection === "tools" ? "active" : ""}`} onClick={() => setActiveSection("tools")}><span>⌘</span><b>Tools</b></button>
          <button className={`primary-nav-item ${activeSection === "capabilities" ? "active" : ""}`} onClick={() => setActiveSection("capabilities")}><span>✧</span><b>Capabilities</b></button>
        </div>
        <div className="primary-nav-bottom"><button className={`primary-nav-item ${activeSection === "settings" ? "active" : ""}`} onClick={() => setActiveSection("settings")}><span>⚙</span><b>Settings</b></button><div className="primary-local" title="Local Agent version"><i/> {appVersion ? `v${appVersion}` : "Local Agent"}</div></div>
      </nav>
      {activeSection === "chat" && <aside className="sidebar">
        <div className="brand"><div className="brand-mark">LA</div><div><strong>Local Agent</strong><small>Chat workspace</small></div><span className="local-dot" title="本机运行" /></div>

        <section className="side-section conversation-section chat-hierarchy">
          <div className="section-heading"><span>对话分类</span><details className="chat-create-menu"><summary title="新建">＋</summary><div className="chat-create-popover"><button onClick={() => createChat(categoryFilter === "全部对话" || categoryFilter === "Project" ? DEFAULT_CHAT_CATEGORY : categoryFilter)}>新建 Chat</button><button onClick={createCategory}>新建分类</button></div></details></div>
          <button className={`category-item ${categoryFilter === "全部对话" ? "active" : ""}`} onClick={() => setCategoryFilter("全部对话")}><span>◷</span>全部对话 <em>{chats.length}</em></button>
          {knownCategories.map((category, index) => {
            const categoryChats = category === "Project"
              ? chats.filter(chat => Boolean(chat.project_id))
              : chats.filter(chat => !chat.project_id && (chat.category || "未分类") === category);
            const projectGroups = category === "Project"
              ? Object.values(categoryChats.reduce((groups, chat) => {
                  const key = chat.project_id;
                  if (!key) return groups;
                  const project = chatProjects.find(item => item.id === key);
                  if (!groups[key]) groups[key] = { id: key, name: project?.name || chat.project_name || "Unnamed Project", chats: [] };
                  groups[key].chats.push(chat);
                  return groups;
                }, {}))
              : [];
            const independentChats = category === "Project" ? [] : categoryChats;
            if (!categoryChats.length && !DEFAULT_CATEGORIES.includes(category) && categoryFilter !== category) return null;
            const expanded = expandedChatCategories[category] !== false;
            return <div key={category} className={`category-tree-node ${categoryFilter === category ? "category-selected" : ""}`}>
              <div className="category-row">
                <button className={`category-item ${categoryFilter === category ? "active" : ""}`} onClick={() => { setCategoryFilter(category); setExpandedChatCategories(current => ({ ...current, [category]: current[category] === false })); }} aria-expanded={expanded}>
                  <span className={`category-dot dot-${index % 4}`} />{category}<em>{categoryChats.length}</em>
                </button>
                {!['Project', "未分类", "Uncategorised"].includes(category) && <details className="category-actions-menu" onClick={event => event.stopPropagation()}>
                  <summary title={`分类操作：${category}`} onKeyDown={event => event.stopPropagation()}>···</summary>
                  <div className="category-actions-popover">
                    <button onClick={() => renameCategory(category)}>重命名</button>
                    <button className="danger" onClick={() => deleteCategory(category)}>删除分类</button>
                  </div>
                </details>}
              </div>
              {expanded && <div className="category-tree-children">
                {projectGroups.map(project => {
                  const projectExpanded = expandedChatProjects[project.id] !== false;
                  return <div className="project-tree-node" key={project.id}>
                    <button className="project-tree-label" aria-expanded={projectExpanded} onClick={() => { setCategoryFilter("Project"); setExpandedChatProjects(current => ({ ...current, [project.id]: current[project.id] === false })); }}>
                      <span className="project-tree-caret">{projectExpanded ? "⌄" : "›"}</span><span className="project-tree-icon">▰</span><span className="project-tree-name">{project.name}</span><em>{project.chats.length}</em>
                    </button>
                    {projectExpanded && <div className="project-tree-chats">
                      {project.chats.map(chat => <div key={chat.id} role="button" tabIndex={0} className={`chat-entry tree-chat-entry ${chat.id === activeChatId ? "selected" : ""}`} onClick={() => setActiveChatId(chat.id)} onKeyDown={event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setActiveChatId(chat.id); } }} title={chat.title}>
                        <span className="chat-bullet">•</span><span className="chat-title">{chat.is_pinned ? "◆ " : ""}{chat.title}</span>
                        <details className="chat-more-menu" onClick={event => event.stopPropagation()}><summary title="More actions" onKeyDown={event => event.stopPropagation()}>···</summary><div className="chat-more-popover">
                          <button onClick={event => { event.stopPropagation(); toggleChatPin(chat); }}>{chat.is_pinned ? "Unpin" : "Pin"}</button>
                          <button onClick={event => { event.stopPropagation(); renameChat(chat); }}>Rename</button>
                          <button onClick={event => { event.stopPropagation(); deleteChat(chat); }}>Delete</button>
                          <label className="chat-move-label">Move to Project<select value="" onChange={event => { event.stopPropagation(); moveChatToProject(chat, event.target.value); }}><option value="">Select Project…</option>{chatProjects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select></label>
                          <button onClick={event => { event.stopPropagation(); removeChatFromProject(chat); }}>Unlink from Project</button>
                        </div></details>
                      </div>)}
                    </div>}
                  </div>;
                })}
                {independentChats.map(chat => <div key={chat.id} role="button" tabIndex={0} className={`chat-entry tree-chat-entry ${chat.id === activeChatId ? "selected" : ""}`} onClick={() => setActiveChatId(chat.id)} onKeyDown={event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setActiveChatId(chat.id); } }} title={chat.title}>
                  <span className="chat-bullet">•</span><span className="chat-title">{chat.is_pinned ? "◆ " : ""}{chat.title}</span>
                  <details className="chat-more-menu" onClick={event => event.stopPropagation()}><summary title="More actions" onKeyDown={event => event.stopPropagation()}>···</summary><div className="chat-more-popover">
                    <button onClick={event => { event.stopPropagation(); toggleChatPin(chat); }}>{chat.is_pinned ? "Unpin" : "Pin"}</button>
                    <button onClick={event => { event.stopPropagation(); renameChat(chat); }}>Rename</button>
                    <button onClick={event => { event.stopPropagation(); deleteChat(chat); }}>Delete</button>
                    <label className="chat-move-label">Move to category<select value={chat.category || "未分类"} onChange={event => { event.stopPropagation(); chooseCategory(chat, event.target.value); }}>{knownCategories.filter(item => item !== "Project").map(item => <option key={item}>{item}</option>)}</select></label>
                    <label className="chat-move-label">Move to Project<select value="" onChange={event => { event.stopPropagation(); moveChatToProject(chat, event.target.value); }}><option value="">Select Project…</option>{chatProjects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select></label>
                  </div></details>
                </div>)}
                {!categoryChats.length && <div className="empty-small">这里还没有对话</div>}
              </div>}
            </div>;
          })}
        </section>

        <div className="sidebar-bottom"><div className="user-row"><div className="user-avatar">LA</div><div><strong>本机用户</strong><small>聊天记录保存在本地</small></div><span className="more">···</span></div></div>
      </aside>}

      <main className="main-panel">
        <header className="topbar"><div className="breadcrumbs"><span>Local Agent</span><b>/</b>{activeSection === "dashboard" && projectBreadcrumb ? <><button className="breadcrumb-link" onClick={() => { setProjectBreadcrumb(null); setProjectBackSignal(value => value + 1); }}>Projects</button><b>/</b><strong className="breadcrumb-current-project">{projectBreadcrumb.name}</strong></> : <strong>{activeSection === "dashboard" ? "Projects" : activeSection === "chat" ? (activeChat?.project_id ? `Project · ${activeChat.project_name || activeChat.project_id}` : (activeChat?.category || "Chat & Inquiry")) : activeSection === "workspace" ? "Workspace" : activeSection === "agents" ? "Agent Management" : activeSection === "tools" ? "Tool Management" : activeSection === "capabilities" ? "System Capabilities" : "Settings"}</strong>}</div><div className="top-actions">{activeSection === "dashboard" && projectBreadcrumb?.status && <span className={`status-pill status-${projectBreadcrumb.status} topbar-project-status`}>{projectStatusLabel(projectBreadcrumb.status)}</span>}<span className="connection"><i /> Ollama local</span>{activeSection === "chat" && <><button className="quiet-button" onClick={() => { setShowContext((show) => !show); }}>Context {Number(currentRequestEstimate || 0).toLocaleString()} / {Number(contextBudgetDisplay || 0).toLocaleString()} <span className="context-count">{contextFiles.length + recentMessages.length}</span></button></>}</div></header>

        {activeSection === "dashboard" ? <Dashboard onChatsChanged={async (chatId) => { await refreshChats(chatId); setCategoryFilter("Project"); }} onProjectSelection={setProjectBreadcrumb} projectBackSignal={projectBackSignal} /> : activeSection === "workspace" ? <WorkspacePage files={files} workspace={workspace} renderTree={renderTree} onUpload={() => fileInputRef.current?.click()} onCreateFolder={() => addFolder("")} /> : activeSection === "agents" ? <AgentManagementPage models={models} modelsLoading={modelsLoading} modelsError={modelsError} onRefreshModels={refreshModels} /> : activeSection === "tools" ? <ToolManagementPage /> : activeSection === "capabilities" ? <CapabilitiesPage /> : activeSection === "settings" ? <SettingsPage models={models} modelsLoading={modelsLoading} modelsError={modelsError} onRefreshModels={refreshModels} projectSettings={projectSettings} projectPathDraft={projectPathDraft} setProjectPathDraft={setProjectPathDraft} updateProjectSettings={updateProjectSettings} searchReady={searchReady} /> : <>


        {showContext && <div className="context-panel">
          <div className="context-panel-head"><div><strong>Context</strong><small>Current request context. Compaction updates the summary without deleting original messages.</small></div><button className="icon-button" onClick={() => setShowContext(false)}>×</button></div>
          <div className="context-usage-block">
            <div className="context-usage-heading"><label>Estimated Input Budget</label><strong>{projectedContextTokens.toLocaleString()} / {contextBudgetDisplay.toLocaleString()} Tokens</strong></div>
            <div className="context-progress-track"><div className={`context-progress-fill ${projectedContextPercent >= 90 ? "is-warning" : ""}`} style={{ width: `${projectedContextPercent}%` }} /></div>
            <div className="context-progress-meta"><span>Estimated usage: {projectedContextPercent}%</span><span>Remaining: {Math.max(0, contextBudgetDisplay - projectedContextTokens).toLocaleString()}</span></div>
            <div className="context-draft-estimate">Draft input: ~{draftTokensEstimate.toLocaleString()} tokens (estimate)</div>
          </div>
          <div className="context-category-list">
            <div className="context-category-row"><span><i className="context-category-dot system-dot" />System Context</span><strong>{activeChat?.last_context_report?.context_categories?.system_context_tokens?.toLocaleString?.() ?? "—"} tokens</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot project-dot" />Project Context</span><strong>{activeChat?.last_context_report?.context_categories?.project_context_tokens?.toLocaleString?.() ?? "—"} tokens</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot dynamic-dot" />Session / Task Context (P5)</span><strong>{activeChat?.last_context_report?.context_categories?.session_context_tokens?.toLocaleString?.() ?? "0"} tokens</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot dynamic-dot" />Current Chat Context</span><strong>{activeChat?.last_context_report?.context_categories?.current_chat_context_tokens?.toLocaleString?.() ?? activeChat?.last_context_report?.context_categories?.dynamic_context_tokens?.toLocaleString?.() ?? "—"} tokens</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot retrieved-dot" />Retrieved Context (other Chats)</span><strong>{activeChat?.last_context_report?.context_categories?.retrieved_context_tokens?.toLocaleString?.() ?? "0"} tokens</strong></div>
          </div>
          <div className="context-grid">
            <div><label>Chat Messages</label><span>{activeChat?.messages?.length || 0}</span></div>
            <div><label>Messages Sent</label><span>{activeChat?.last_context_report?.messages_sent ?? "—"}</span></div>
            <div><label>Chat Summary</label><span>{activeChat?.last_context_report?.summary_included ? "Used" : "Not used"}</span></div>
            <div><label>Cross-chat Memory</label><span>{activeChat?.last_context_report?.cross_chat_context_included ? "Retrieved" : "Not retrieved"}</span></div>
            <div><label>Estimated Input Tokens</label><span>{activeChat?.last_context_report?.estimated_request_tokens?.toLocaleString?.() ?? "—"}</span></div>
            <div><label>Actual Input Tokens</label><span>{activeChat?.last_context_report?.actual_input_tokens?.toLocaleString?.() ?? "Not available"}</span></div>
            <div><label>Actual Output Tokens</label><span>{activeChat?.last_context_report?.actual_output_tokens?.toLocaleString?.() ?? "Not available"}</span></div>
            <div><label>Application Budget</label><span>{contextBudgetDisplay.toLocaleString()}</span></div>
            <div><label>Attached Files</label><span>{contextFiles.length}</span></div>
          </div>
          {contextFiles.length > 0 && <div className="context-file-list">{contextFiles.map((path) => <span key={path}>▤ {path}</span>)}</div>}
          <div className="context-compact-row"><div><strong>Compact to Minimum</strong><small>Summarize older messages and keep the original chat history intact.</small></div><button className="primary-button compact-action" disabled={compacting || !activeChat?.messages?.length} onClick={compactActiveChat}>{compacting ? "Compacting…" : "Compact to Minimum"}</button></div>
          {compactionResult && <div className="context-compact-result"><strong>{compactionResult.status === "already_minimized" ? "Context is already at minimum" : compactionResult.status === "no_savings" ? "No further token reduction" : `Compaction complete · Summary V${compactionResult.summary_version}`}</strong><span>{Number(compactionResult.tokens_before).toLocaleString()} → {Number(compactionResult.tokens_after).toLocaleString()} estimated tokens</span><span>{compactionResult.status === "already_minimized" ? "No additional messages can be compacted." : compactionResult.status === "no_savings" ? "The previous summary was retained because the new summary was not shorter." : `Saved ${Number(compactionResult.tokens_saved).toLocaleString()} tokens · ${compactionResult.preserved_message_count} original messages preserved.`}</span></div>}
        </div>}

        <div className="conversation-area" ref={conversationAreaRef} onScroll={(event) => { const el = event.currentTarget; setShowScrollBottom(el.scrollHeight - el.scrollTop - el.clientHeight > 180); }}>
          {activeChat?.messages?.length ? (
            <div className="message-stack">
              {/* Quick project card buttons are live only on the latest assistant message. */}
              {activeChat.messages.filter((item) => item.role !== "tool" && !(item.role === "assistant" && item.tool_calls?.length)).map((item, index) => (
                <div key={`${item.created_at || index}-${index}`} className={`message-row ${item.role}`}>
                  {item.role === "assistant" && <div className="assistant-avatar">LA</div>}
                  <div className={`message-bubble ${item.role}`}>
                    {item.role === "assistant" && <div className="message-author">Local Agent</div>}
                    <div className="message-content"><MarkdownContent content={item.content} /></div>
                    {item.context_files?.length > 0 && <div className="message-attachments">{item.context_files.map(path => <a key={path} href={`${API}/attachments/download?path=${encodeURIComponent(path)}`} target="_blank" rel="noreferrer" title="打开或下载附件">▤ {path.split(/[\\\\/]/).pop()}</a>)}</div>}
                    {item.ui_confirmation?.kind === "initiation_package_confirmation" && <InitiationPackageCard confirmation={item.ui_confirmation} actions={item.ui_actions || []} busy={busy} onAction={executeChatAction}/>}
                    {item.ui_confirmation?.kind === "proposal_confirmation" && <ProposalConfirmationCard confirmation={item.ui_confirmation} actions={item.ui_actions || []} busy={busy} onAction={executeChatAction} />}
                    {!item.ui_confirmation && item.ui_actions?.length > 0 && !(item.ui_actions[0]?.type?.startsWith("quick_project.") && item !== latestAssistantMessage) && <div className="chat-action-panel"><div className="chat-action-heading">{item.ui_actions[0]?.type?.startsWith("quick_project.") ? "" : "可执行操作"}</div>{item.ui_actions.map((action, actionIndex) => <button key={`${action.type}-${actionIndex}`} className={`chat-action-button ${action.type === "proposal.formal_approve" || action.type === "quick_project.confirm" || action.type === "project.resume" ? "primary" : ""}`} disabled={busy && action.type !== "project.open_folder"} onClick={() => executeChatAction(action)}>{action.label}</button>)}</div>}
                    {item.pending && <div className="message-delivery-status">已发送 · 等待 Main Agent 回复</div>}
                    {item.failed && <div className="message-delivery-status failed">发送未完成，请检查连接后重试</div>}
                    {item.actions?.length > 0 && <div className="tool-activity"><strong>执行记录</strong>{item.actions.map((action, actionIndex) => <span key={`${action}-${actionIndex}`}>{formatActivity(action)}</span>)}</div>}
                    {item.artifacts?.length > 0 && <div className="chat-artifacts"><strong>生成的文件</strong>{item.artifacts.map((artifact) => <div className="chat-artifact" key={artifact.artifact_id}><div><b>{artifact.artifact_name}</b><small>{artifact.artifact_type?.toUpperCase()} · {Number(artifact.file_size || 0).toLocaleString()} bytes · {artifact.status}</small></div><a href={`http://127.0.0.1:8000${artifact.download_url}`} target="_blank" rel="noreferrer">下载文件</a></div>)}</div>}
                  </div>
                  {item.role === "user" && <div className="user-avatar message-user-avatar">你</div>}
                </div>
              ))}
              {busy && <div className="message-row assistant"><div className="assistant-avatar">LA</div><div className="message-bubble assistant"><div className="typing"><i /><i /><i /> Main Agent 正在处理你的请求</div></div></div>}
            </div>
          ) : (
            <div className="welcome-state"><div className="welcome-symbol">✳</div><div className="eyebrow">MAIN AGENT</div><h1>你好，今天想处理什么？</h1><p>可以直接提问、讨论想法，或安排 Local Agent 处理项目工作。</p>{!activeChat && <button className="start-chat-button" onClick={() => createChat("工作")}>＋ 新建对话</button>}<div className="suggestion-grid"><button onClick={() => setMessage("解释一下我选中的文件内容")}> <span>▤</span><strong>理解文件</strong><small>勾选工作区文件后提问</small></button><button onClick={() => setMessage("/搜索 今日 AI 相关重要新闻")}> <span>⌕</span><strong>搜索网页</strong><small>用 /搜索 开始一条查询</small></button><button onClick={() => setMessage("帮我启动一个新项目：先澄清需求，再准备完整立项方案，包含 Business、Data、Technical Scope、Readiness、任务计划和团队资源；准备好后提交一次立项审批，不要提前创建正式 Project。")}> <span>▣</span><strong>项目立项</strong><small>通过聊天准备完整项目方案</small></button><button onClick={() => setMessage("帮我梳理这个想法：")}> <span>✎</span><strong>整理想法</strong><small>把零散内容变成清晰计划</small></button></div></div>
          )}
        </div>

        {showScrollBottom && <button className="scroll-bottom-button" title="滚动到最新消息（⌘↓）" onClick={() => { const area = conversationAreaRef.current; area?.scrollTo({ top: area.scrollHeight, behavior: "smooth" }); }}>↓</button>}
        <div className="composer-wrap">
          {error && <div className="error-banner">{error}</div>}

          <form className="composer" onSubmit={sendMessage}>
            {contextFiles.length > 0 && <div className="attached-context">本轮包含 {contextFiles.length} 个文件：{contextFiles.map((path) => <span key={path}>{path.split("/").pop()} <button type="button" onClick={() => toggleContext(path)}>×</button></span>)}</div>}
            <textarea ref={composerTextareaRef} value={message} onChange={(event) => setMessage(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey && !event.metaKey && !event.ctrlKey && !event.nativeEvent.isComposing) { event.preventDefault(); sendMessage(); } }} placeholder="向 Main Agent 描述问题或工作目标…（Enter 发送，Shift + Enter 换行）" rows={2} />
            <div className="composer-toolbar"><div className="tool-buttons"><button type="button" className="tool-chip" onClick={() => addToolPrefix("/搜索")} title={searchReady ? "插入 /搜索 工具命令" : "配置 SerpApi key 后可用"}><span className="tool-icon search-icon">⌕</span>搜索{!searchReady && <small>未配置</small>}</button><button type="button" className={`tool-chip ${contextFiles.length ? "tool-active" : ""}`} onClick={() => chatFileInputRef.current?.click()}><span className="tool-icon">＋</span>添加文件</button><button type="button" className="tool-chip context-tool" onClick={() => setShowContext((show) => !show)}>上下文管理</button></div><button type="submit" className="send-button" disabled={busy || (!message.trim() && !contextFiles.length)}><span>↑</span></button></div>
          </form>
          <div className="composer-foot"><span>{notice || error || "本地运行 · 内容保存在此设备"}</span><span>模型可能会出错，请检查重要结果</span></div>
        </div>
        </>}
      </main>
    </div>
  );
}

function projectStatusLabel(status) {
  return ({ new: "New", proposal_submitted: "Pending Approval", planning_authorized: "Ready to Start", formal_project_approved: "Ready to Start", execution_authorized: "Ready to Start", in_progress: "Executing", executing: "Executing", paused: "Paused", blocked: "Blocked", failed: "Failed", accepted: "Completed", completed: "Completed", archived: "Archived", rejected: "Cancelled", cancelled: "Cancelled", planning: "New", active: "Executing", on_hold: "Paused", closed: "Archived" })[status] || status || "Unknown";
}
function projectDisplayStatus(project) {
  if (!project) return "Unknown";
  const lifecycle = project.lifecycle_status;
  // A finished Project stays Completed even though lifecycle may still read in_progress.
  if (project.status === "completed" || lifecycle === "completed" || lifecycle === "accepted") return "Completed";
  // A paused/failed latest Run overrides the long-lived lifecycle marker.
  // Otherwise lifecycle=in_progress would keep displaying Executing forever.
  if (project.status === "on_hold" || project.latest_run?.status === "paused" || project.latest_run?.status === "failed") return project.latest_run?.status === "failed" ? "Failed" : "Paused";
  if (lifecycle === "in_progress" || project.active_execution_run || project.active_run || project.dispatch_worker_running) return "Executing";
  if (Number(project.blocked_task_count || project.task_counts?.blocked || 0) > 0) return "Blocked";
  if (Number(project.failed_execution_count || 0) > 0 && !project.active_execution_run) return "Failed";
  if (lifecycle === "accepted" || lifecycle === "completed" || project.status === "completed") return "Completed";
  if (lifecycle === "archived" || project.status === "closed") return "Archived";
  if (lifecycle === "rejected" || project.status === "cancelled") return "Cancelled";
  if (lifecycle === "proposal_submitted") return "Pending Approval";
  if (["formal_project_approved", "execution_authorized", "planning_authorized"].includes(lifecycle)) return "Ready to Start";
  if (project.status === "on_hold") return "Paused";
  return "New";
}
function projectStatusClass(status) {
  return ({ Executing: "status-active", Completed: "status-done", "Pending Approval": "status-pending", "Ready to Start": "status-pending", Paused: "status-paused", Blocked: "status-blocked", Failed: "status-failed", Archived: "status-archived" })[status] || "status-pending";
}
function taskStatusLabel(status) {
  return ({ not_started: "Not Started", in_progress: "In Progress", blocked: "Blocked", under_review: "Under Review", rework_required: "Rework Required", completed: "Completed", cancelled: "Cancelled" })[status] || status || "Unknown";
}
function Dashboard({ onChatsChanged, onProjectSelection, projectBackSignal }) {
  const [projects, setProjects] = useState([]);
  const [projectPrompt, setProjectPrompt] = useState(null);
  const [promptDraft, setPromptDraft] = useState("");
  const [promptLoading, setPromptLoading] = useState(false);
  const [promptSaving, setPromptSaving] = useState(false);
  const [projectKnowledge, setProjectKnowledge] = useState([]);
  const [knowledgeTitle, setKnowledgeTitle] = useState("");
  const [knowledgeContent, setKnowledgeContent] = useState("");
  const [knowledgeType, setKnowledgeType] = useState("technical");
  const [promptVersions, setPromptVersions] = useState([]);
  const [selectedPromptVersion, setSelectedPromptVersion] = useState(null);
  const [promptModalContent, setPromptModalContent] = useState("");
  const [promptModalLoading, setPromptModalLoading] = useState(false);
  const [promptModalSaving, setPromptModalSaving] = useState(false);
  const [selectedProjectId, setSelectedProjectId] = useState(null);
  const [projectDetail, setProjectDetail] = useState(null);
  const [projectOverview, setProjectOverview] = useState(null);
  const [projectTasks, setProjectTasks] = useState([]);
  const [projectChats, setProjectChats] = useState([]);
  const [lastOpenedChatId, setLastOpenedChatId] = useState(null);
  const [selectedProjectChat, setSelectedProjectChat] = useState(null);
  const [projectChatDraft, setProjectChatDraft] = useState("");
  const [projectChatAttachments, setProjectChatAttachments] = useState([]);
  const projectChatFileInputRef = useRef(null);
  const [projectChatBusy, setProjectChatBusy] = useState(false);
  const [showProjectContext, setShowProjectContext] = useState(false);
  const [projectContextConfig, setProjectContextConfig] = useState(null);
  const [projectCompacting, setProjectCompacting] = useState(false);
  const [projectCompactionResult, setProjectCompactionResult] = useState(null);
  const projectChatMessagesRef = useRef(null);
  const projectChatSelectionRequestRef = useRef(0);
  useEffect(() => { setProjectChatAttachments([]); }, [selectedProjectChat?.id]);
  const [workspaceTab, setWorkspaceTab] = useState("workspace");
  const [teamPlan, setTeamPlan] = useState(null);
  const [teamPlanBusy, setTeamPlanBusy] = useState(false);
  const [projectTeam, setProjectTeam] = useState(null);
  const [taskPlanAnalysis, setTaskPlanAnalysis] = useState(null);
  const [taskPlanVersions, setTaskPlanVersions] = useState([]);
  const [selectedTaskPlanVersion, setSelectedTaskPlanVersion] = useState(null);
  const [taskPlanVersionLoading, setTaskPlanVersionLoading] = useState(false);
  const [showPlanHistory, setShowPlanHistory] = useState(false);
  const [selectedExecutionTask, setSelectedExecutionTask] = useState(null);
  const [taskDetailTab, setTaskDetailTab] = useState("steps");
  const [taskPlanBusy, setTaskPlanBusy] = useState(false);
  const [executionOverview, setExecutionOverview] = useState(null);
  const [executionBusy, setExecutionBusy] = useState(false);
  const [teamFormationBusy, setTeamFormationBusy] = useState(false);
  const [capabilityGaps, setCapabilityGaps] = useState([]);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");

  const loadProjects = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const data = await request("/v1/projects");
      setProjects(Array.isArray(data) ? data : []);
      if (selectedProjectId && !data.some((p) => p.id === selectedProjectId)) {
        setSelectedProjectId(null); setProjectDetail(null); setProjectOverview(null); setProjectTasks([]); setSelectedProjectChat(null);
      }
    } catch (err) { setError(`无法读取项目列表：${err.message}`); }
    finally { setLoading(false); }
  }, [selectedProjectId]);
  useEffect(() => { loadProjects(); }, [loadProjects]);
  useEffect(() => {
    if (selectedProjectId) return undefined;
    let cancelled = false;
    const refreshStatuses = async () => {
      try { const data = await request("/v1/projects"); if (!cancelled) setProjects(Array.isArray(data) ? data : []); } catch { /* Keep last known list; status polling is read-only. */ }
    };
    const timer = window.setInterval(refreshStatuses, 6000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [selectedProjectId]);
  useEffect(() => {
    if (!projectBackSignal) return;
    setSelectedProjectId(null); setProjectDetail(null); setProjectTasks([]); setSelectedProjectChat(null); setTaskPlanVersions([]); setSelectedTaskPlanVersion(null);
  }, [projectBackSignal]);
  useEffect(() => {
    if (selectedProjectId && projectDetail?.name) onProjectSelection?.({ id: selectedProjectId, name: projectDetail.name, status: projectDetail.status });
    else onProjectSelection?.(null);
  }, [selectedProjectId, projectDetail?.name, projectDetail?.status, onProjectSelection]);
  useEffect(() => {
    if (!selectedProjectId || workspaceTab !== "overview") return;
    let active = true;
    request(`/v1/projects/${selectedProjectId}/overview`)
      .then(data => { if (active) setProjectOverview(data); })
      .catch(err => { if (active) setError(`无法刷新项目 Overview：${err.message}`); });
    return () => { active = false; };
  }, [selectedProjectId, workspaceTab]);
  useEffect(() => {
    request("/ollama-runtime-config").then(setProjectContextConfig).catch(() => setProjectContextConfig(null));
  }, []);

  const latestTaskPlanVersion = taskPlanVersions.reduce((latest, version) => (
    !latest || Number(version.version || 0) > Number(latest.version || 0) ? version : latest
  ), null);
  const latestTaskPlanApproved = latestTaskPlanVersion?.status === "approved";
  const projectContextBudget = Number(projectContextConfig?.config?.application_budget_tokens || 28672);
  const projectContextReport = selectedProjectChat?.last_context_report || null;
  const projectContextCategories = projectContextReport?.context_categories || {};
  const projectContextCategoryEstimate = [
    projectContextCategories.system_context_tokens,
    projectContextCategories.project_context_tokens,
    projectContextCategories.current_chat_context_tokens ?? projectContextCategories.dynamic_context_tokens,
    projectContextCategories.retrieved_context_tokens,
  ].reduce((total, value) => total + Math.max(0, Number(value) || 0), 0);
  const projectContextEstimate = Number(projectContextReport?.estimated_request_tokens) > 0
    ? Number(projectContextReport.estimated_request_tokens)
    : projectContextCategoryEstimate;
  const projectDraftTokensEstimate = projectChatDraft ? Math.max(1, Math.ceil(projectChatDraft.length / 2.6)) : 0;
  const projectProjectedContextTokens = projectContextEstimate + projectDraftTokensEstimate;
  const projectProjectedContextPercent = Math.min(100, Math.round(projectProjectedContextTokens / Math.max(1, projectContextBudget) * 100));

  useEffect(() => {
    const area = projectChatMessagesRef.current;
    if (area) area.scrollTo({ top: area.scrollHeight, behavior: "smooth" });
  }, [selectedProjectChat?.id, selectedProjectChat?.messages?.length, projectChatBusy]);

  async function openProject(id) {
    projectChatSelectionRequestRef.current += 1;
    setSelectedProjectId(id); setDetailLoading(true); setPromptLoading(true); setProjectPrompt(null); setPromptDraft(""); setError("");
    setTeamPlan(null); setProjectTeam(null); setCapabilityGaps([]); setExecutionOverview(null);
    setTaskPlanAnalysis(null); setTaskPlanVersions([]); setProjectOverview(null); setShowPlanHistory(false); setSelectedExecutionTask(null);
    try {
      // Project Detail is a read-only page load. All data below is fetched from
      // persisted APIs; no Main Agent / Ollama inference is allowed here.
      const [detail, tasks, chatWorkspace, overview] = await Promise.all([
        request(`/v1/projects/${id}`), request(`/v1/projects/${id}/tasks`), request(`/v1/projects/${id}/chats`),
        request(`/v1/projects/${id}/overview`)
      ]);
      setProjectDetail(detail); setProjectOverview(overview); setProjectTasks(Array.isArray(tasks) ? tasks : []);
      setProjectChats(chatWorkspace.chats || []); setLastOpenedChatId(chatWorkspace.last_opened_chat_id || null);
      setSelectedProjectChat(null); setProjectChatDraft("");
      setWorkspaceTab("workspace");

      // Load secondary workspace records concurrently. Team Plan is read only;
      // Resource Analysis is started exclusively by the explicit user action.
      const secondary = await Promise.allSettled([
        request(`/v1/projects/${id}/execution/overview`),
        request(`/v1/projects/${id}/task-plan/analysis`),
        request(`/v1/projects/${id}/task-plan/versions`),
        request(`/v1/projects/${id}/team-plan`),
        request(`/v1/projects/${id}/team`),
        request(`/v1/capability-requests?project_id=${encodeURIComponent(id)}`),
      ]);
      const [executionResult, analysisResult, versionsResult, teamPlanResult, teamResult, gapsResult] = secondary;
      setExecutionOverview(executionResult.status === "fulfilled" ? executionResult.value : null);
      setTaskPlanAnalysis(analysisResult.status === "fulfilled" ? analysisResult.value : null);
      setTaskPlanVersions(versionsResult.status === "fulfilled" && Array.isArray(versionsResult.value) ? versionsResult.value : []);
      setTeamPlan(teamPlanResult.status === "fulfilled" ? teamPlanResult.value || null : null);
      setProjectTeam(teamResult.status === "fulfilled" ? teamResult.value : null);
      setCapabilityGaps(gapsResult.status === "fulfilled" && Array.isArray(gapsResult.value) ? gapsResult.value : []);

      const promptData = await Promise.allSettled([
        request(`/v1/projects/${id}/prompt`),
        request(`/v1/projects/${id}/knowledge?status=all`),
        request(`/v1/projects/${id}/prompt/versions`),
      ]);
      const [promptResult, knowledgeResult, promptHistoryResult] = promptData;
      if (promptResult.status === "fulfilled") {
        setProjectPrompt(promptResult.value);
        setPromptDraft(promptResult.value.content || "");
      }
      setProjectKnowledge(knowledgeResult.status === "fulfilled" && Array.isArray(knowledgeResult.value) ? knowledgeResult.value : []);
      setPromptVersions(promptHistoryResult.status === "fulfilled" && Array.isArray(promptHistoryResult.value) ? promptHistoryResult.value : []);

      // Chat content is independent of the Project Detail shell. Start loading it
      // without making the workspace's initial render wait for the full history.
      const preferredChatId = chatWorkspace.last_opened_chat_id || chatWorkspace.chats?.[0]?.id;
      if (preferredChatId) selectProjectChat(preferredChatId, id);
    } catch (err) {
      setError(`无法读取项目详情：${err.message}`); setProjectDetail(null); setProjectOverview(null); setProjectTasks([]);
    } finally { setDetailLoading(false); setPromptLoading(false); }
  }

  async function refreshProjectTeamState(projectId = selectedProjectId) {
    if (!projectId) return;
    const [planResult, teamResult, gapsResult] = await Promise.allSettled([
      request(`/v1/projects/${projectId}/team-plan`),
      request(`/v1/projects/${projectId}/team`),
      request(`/v1/capability-requests?project_id=${encodeURIComponent(projectId)}`),
    ]);
    if (planResult.status === "fulfilled") setTeamPlan(planResult.value || null);
    if (teamResult.status === "fulfilled") setProjectTeam(teamResult.value || null);
    if (gapsResult.status === "fulfilled") setCapabilityGaps(Array.isArray(gapsResult.value) ? gapsResult.value : []);
  }

  async function refreshProjectChats(projectId = selectedProjectId) {
    if (!projectId) return;
    const data = await request(`/v1/projects/${projectId}/chats`);
    setProjectChats(data.chats || []);
    setLastOpenedChatId(data.last_opened_chat_id || null);
  }

  const selectedProjectChatId = selectedProjectChat?.id || null;
  const selectedProjectChatLoading = Boolean(selectedProjectChat?.loading);
  const selectedProjectChatLastSequence = Math.max(0, ...(selectedProjectChat?.messages || []).map(item => Number(item.sequence) || 0));
  useEffect(() => {
    if (!selectedProjectId || !selectedProjectChatId || selectedProjectChatLoading || projectChatBusy) return undefined;
    let cancelled = false;
    const check = async () => {
      if (document.visibilityState !== "visible") return;
      try {
        const revision = await request(`/chats/${selectedProjectChatId}/revision`);
        if (cancelled || revision.last_sequence <= selectedProjectChatLastSequence) return;
        const chat = await request(`/v1/projects/${selectedProjectId}/chats/${selectedProjectChatId}`);
        if (!cancelled) setSelectedProjectChat(current => current?.id === selectedProjectChatId ? { ...chat, loading: false } : current);
      } catch { /* transient; try again on the next tick */ }
    };
    const timer = window.setInterval(check, 8000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [selectedProjectId, selectedProjectChatId, selectedProjectChatLoading, selectedProjectChatLastSequence, projectChatBusy]);

  async function selectProjectChat(chatId, projectId = selectedProjectId) {
    if (!chatId || !projectId) return;
    const requestSequence = ++projectChatSelectionRequestRef.current;
    // Give immediate visual feedback and avoid blocking the click on a full-chat-list fetch.
    const listItem = projectChats.find(item => item.id === chatId);
    setSelectedProjectChat(current => current?.id === chatId ? current : {
      ...(listItem || {}), id: chatId, messages: [], loading: true
    });
    setLastOpenedChatId(chatId);
    setError("");
    try {
      const chat = await request(`/v1/projects/${projectId}/chats/${chatId}`);
      if (requestSequence !== projectChatSelectionRequestRef.current) return;
      setSelectedProjectChat({ ...chat, loading: false });
      // Persist the selection without delaying the chat content becoming usable.
      request(`/v1/projects/${projectId}/last-opened-chat`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ chat_id: chatId })
      }).catch(err => setError(`无法保存最近打开的 Chat：${err.message}`));
    } catch (err) {
      if (requestSequence === projectChatSelectionRequestRef.current) {
        setSelectedProjectChat(current => current?.id === chatId ? { ...current, loading: false } : current);
        setError(`无法打开 Chat：${err.message}`);
      }
    }
  }

  async function createProjectChat() {
    if (!selectedProjectId) return;
    try {
      const chat = await request("/chats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category: "Project", project_id: selectedProjectId }),
      });
      await refreshProjectChats();
      await onChatsChanged?.(chat.id);
      await selectProjectChat(chat.id);
    } catch (err) { setError(`无法创建 Chat：${err.message}`); }
  }

  async function executeProjectChatAction(action) {
    if (action.type === "project.open_folder") { await openProjectFolder(action, setError); return; }
    if (action.type === "project.resume") {
      await resumeProjectFromChat(action, selectedProjectChat?.id, setError);
      if (selectedProjectChat?.id && selectedProjectId) {
        const chat = await request(`/v1/projects/${selectedProjectId}/chats/${selectedProjectChat.id}`).catch(() => null);
        if (chat) setSelectedProjectChat({ ...chat, loading: false });
      }
      return;
    }
    if (!selectedProjectChat || projectChatBusy) return;
    if (action.type === "initiation.request_changes") {
      const comment = window.prompt("Describe the changes required:");
      if (comment === null || !comment.trim()) return;
      action = { ...action, comment: comment.trim() };
    }
    if (action.type === "proposal.formal_approve" || action.type === "initiation.approve") {
      const confirmed = window.confirm(action.type === "initiation.approve"
        ? `Approve the complete Project Initiation Package and create the formal Project?\n\nProposal ID: ${action.proposal_id}\n\nThis creates the approved baseline but does not authorise execution.`
        : `Confirm formal approval and Project creation?\n\n${action.proposal_title || action.proposal_id}\nProposal ID: ${action.proposal_id}\n\nExecution will not be authorised by this approval.`);
      if (!confirmed) return;
    }
    setProjectChatBusy(true);
    try {
      const result = await request(`/chats/${selectedProjectChat.id}/actions`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: action.type, proposal_id: action.proposal_id, snapshot_hash: action.snapshot_hash || null, comment: action.comment || "" }) });
      setSelectedProjectChat(result.chat);
      await refreshProjectChats();
    } catch (err) { setError(`Action failed: ${err.message}`); }
    finally { setProjectChatBusy(false); }
  }

  async function uploadProjectChatAttachments(list) {
    const chosen = Array.from(list || []);
    if (!chosen.length || !selectedProjectChat?.id) return;
    setError("");
    const uploaded = [];
    const failures = [];
    for (const file of chosen) {
      const form = new FormData();
      form.append("file", file, file.name);
      try {
        const result = await request(`/chats/${selectedProjectChat.id}/attachments`, { method: "POST", body: form });
        uploaded.push(result);
      } catch (err) {
        failures.push(`${file.name}: ${err.message}`);
      }
    }
    const eligible = uploaded.filter(item => item.context_eligible);
    if (eligible.length) {
      setProjectChatAttachments(current => {
        const byPath = new Map(current.map(item => [item.path, item]));
        eligible.forEach(item => byPath.set(item.path, item));
        return Array.from(byPath.values());
      });
    }
    if (uploaded.length) {
      setNotice(`已上传 ${uploaded.length} 个附件并登记到全局资源库；${eligible.length} 个可用于当前 Chat 上下文`);
    }
    if (failures.length) setError(`部分附件上传失败：${failures.join("；")}`);
  }

  async function sendProjectChatMessage(event) {
    event?.preventDefault();
    if (!selectedProjectChat || !projectChatDraft.trim() || projectChatBusy) return;
    const content = projectChatDraft.trim();
    const chatId = selectedProjectChat.id;
    const attachmentPaths = projectChatAttachments.map(item => item.path);
    const userLocalId = `project-user-${Date.now()}`;
    const assistantLocalId = `project-stream-${Date.now()}`;
    let streamedText = "";
    setProjectChatDraft("");
    setProjectChatAttachments([]);
    setProjectChatBusy(true);
    setError("");
    setSelectedProjectChat(current => ({ ...current, messages: [
      ...(current?.messages || []),
      { role: "user", content, context_files: attachmentPaths, created_at: new Date().toISOString(), _local_id: userLocalId },
      { role: "assistant", content: "", created_at: new Date().toISOString(), _local_id: assistantLocalId, streaming: true },
    ] }));
    try {
      const requestId = globalThis.crypto?.randomUUID?.() || `turn-${Date.now()}`;
      const response = await fetch(`${API}/chats/${chatId}/messages/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "text/event-stream" },
        body: JSON.stringify({ content, context_files: attachmentPaths, request_id: requestId }),
      });
      const result = await consumeSSE(response, delta => {
        streamedText += delta;
        setSelectedProjectChat(current => current?.id === chatId ? {
          ...current,
          messages: (current.messages || []).map(item => item._local_id === assistantLocalId ? { ...item, content: streamedText } : item),
        } : current);
      }, () => recoverChatTurn(chatId, requestId, recoveredChat => {
        setSelectedProjectChat(recoveredChat);
      }));
      if (result.chat) setSelectedProjectChat(result.chat);
      await refreshProjectChats();
      if (/(?:安排|组建|组织|配置).{0,20}(?:团队|team)|(?:团队|team).{0,20}(?:安排|组建|规划|配置)|(?:generate|form|organise|organize|staff).{0,20}team/i.test(content)) {
        await refreshProjectTeamState();
      }
    } catch (err) {
      setError(`消息发送失败：${err.message}`);
      setSelectedProjectChat(current => current?.id === chatId ? {
        ...current,
        messages: (current.messages || []).map(item => item._local_id === assistantLocalId
          ? { ...item, content: streamedText || "响应中断，尚未收到完整回复。", streaming: false, failed: true }
          : item),
      } : current);
      setProjectChatAttachments(current => [...current, ...attachmentPaths.map(path => ({ path, name: path.split("/").pop() }))]);
    } finally {
      setProjectChatBusy(false);
      setSelectedProjectChat(current => current?.id === chatId ? {
        ...current, messages: (current.messages || []).map(item => item._local_id === assistantLocalId ? { ...item, streaming: false } : item),
      } : current);
    }
  }

  async function renameProjectChat(chat) {
    const title = window.prompt("Rename project chat:", chat.title);
    if (!title?.trim() || title.trim() === chat.title) return;
    try {
      await request(`/chats/${chat.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: title.trim() }) });
      if (selectedProjectChat?.id === chat.id) setSelectedProjectChat(current => ({ ...current, title: title.trim() }));
      await refreshProjectChats();
      await onChatsChanged?.(chat.id);
    } catch (err) { setError(err.message); }
  }

  async function toggleProjectChatPin(chat) {
    try {
      await request(`/chats/${chat.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ is_pinned: !chat.is_pinned }) });
      await refreshProjectChats();
      await onChatsChanged?.(chat.id);
    } catch (err) { setError(err.message); }
  }

  async function deleteProjectChat(chat) {
    if (!window.confirm(`Delete project chat “${chat.title}” and its message history? This cannot be undone.`)) return;
    try {
      await request(`/chats/${chat.id}`, { method: "DELETE" });
      if (selectedProjectChat?.id === chat.id) { setSelectedProjectChat(null); setLastOpenedChatId(null); await request(`/v1/projects/${selectedProjectId}/last-opened-chat`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ chat_id: null }) }); }
      await refreshProjectChats();
      await onChatsChanged?.(null);
    } catch (err) { setError(err.message); }
  }

  async function compactProjectChat() {
    if (!selectedProjectChat?.id || projectCompacting) return;
    setProjectCompacting(true);
    setProjectCompactionResult(null);
    try {
      const result = await request(`/chats/${selectedProjectChat.id}/compact`, { method: "POST" });
      setProjectCompactionResult(result);
      await refreshProjectChats();
      await selectProjectChat(selectedProjectChat.id);
      await onChatsChanged?.(selectedProjectChat.id);
    } catch (err) { setError(`Context compaction failed: ${err.message}`); }
    finally { setProjectCompacting(false); }
  }

  async function refreshExecutionOverview() {
    if (!selectedProjectId) return;
    const [overview, tasks, analysis, versions, team] = await Promise.all([
      request(`/v1/projects/${selectedProjectId}/execution/overview`),
      request(`/v1/projects/${selectedProjectId}/tasks`),
      request(`/v1/projects/${selectedProjectId}/task-plan/analysis`),
      request(`/v1/projects/${selectedProjectId}/task-plan/versions`),
      request(`/v1/projects/${selectedProjectId}/team`),
    ]);
    setExecutionOverview(overview);
    setProjectTasks(Array.isArray(tasks) ? tasks : []);
    setTaskPlanAnalysis(analysis);
    setTaskPlanVersions(Array.isArray(versions) ? versions : []);
    setProjectTeam(team || null);
  }

  useEffect(() => {
    if (workspaceTab === "tasks") setWorkspaceTab("execution");
    if (!selectedProjectId) return undefined;
    let cancelled = false;
    const sync = async () => {
      try {
        const requests = [request(`/v1/projects/${selectedProjectId}/execution/overview`), request(`/v1/projects/${selectedProjectId}`)];
        if (workspaceTab === "execution" || workspaceTab === "team") requests.push(request(`/v1/projects/${selectedProjectId}/tasks`), request(`/v1/projects/${selectedProjectId}/team`));
        if (workspaceTab === "execution") requests.push(request(`/v1/projects/${selectedProjectId}/task-plan/analysis`), ...(showPlanHistory ? [request(`/v1/projects/${selectedProjectId}/task-plan/versions`)] : []));
        const values = await Promise.all(requests);
        if (cancelled) return;
        setExecutionOverview(values[0]); setProjectDetail(current => current ? { ...current, ...values[1] } : values[1]);
        let index = 2;
        if (workspaceTab === "execution" || workspaceTab === "team") { setProjectTasks(Array.isArray(values[index]) ? values[index] : []); setProjectTeam(values[index + 1] || null); index += 2; }
        if (workspaceTab === "execution") { setTaskPlanAnalysis(values[index]); index += 1; if (showPlanHistory) setTaskPlanVersions(Array.isArray(values[index]) ? values[index] : []); }
      } catch { /* Keep the last known snapshot; automatic polling does not create activity logs. */ }
    };
    sync();
    const timer = window.setInterval(sync, 6000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [selectedProjectId, workspaceTab, showPlanHistory]);

  async function runExecutionAction(path, body = {}) {
    if (!selectedProjectId) return;
    setExecutionBusy(true); setError("");
    try {
      await request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      await refreshExecutionOverview();
    } catch (err) { setError(`Execution action failed: ${err.message}`); }
    finally { setExecutionBusy(false); }
  }

  async function executeProjectTask(taskId) {
    setExecutionBusy(true); setError("");
    try {
      await request(`/v1/tasks/${taskId}/execute`, { method: "POST" });
      await refreshExecutionOverview();
    } catch (err) { setError(`Task execution failed: ${err.message}`); }
    finally { setExecutionBusy(false); }
  }

  async function reviewProjectTask(taskId, decision) {
    const comment = decision === "accept" ? "Accepted by Main Agent review." : "Revision required. Review the result and address the outstanding acceptance criteria.";
    await runExecutionAction(`/v1/tasks/${taskId}/review`, { decision, comment });
  }

  async function refreshTaskPlan() {
    if (!selectedProjectId) return;
    const [analysis, versions] = await Promise.all([request(`/v1/projects/${selectedProjectId}/task-plan/analysis`), request(`/v1/projects/${selectedProjectId}/task-plan/versions`)]);
    setTaskPlanAnalysis(analysis); setTaskPlanVersions(Array.isArray(versions) ? versions : []);
  }

  async function saveTaskPlanVersion() {
    if (!selectedProjectId || !projectTasks.length) return;
    setTaskPlanBusy(true); setError("");
    try {
      await request(`/v1/projects/${selectedProjectId}/task-plan/versions`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ change_summary: "Task Plan submitted for Product Owner review", status: "pending_approval" }) });
      await refreshTaskPlan();
    } catch (err) { setError(`无法提交 Task Plan：${err.message}`); }
    finally { setTaskPlanBusy(false); }
  }

  async function viewTaskPlanVersion(versionId) {
    if (!selectedProjectId) return;
    setTaskPlanVersionLoading(true);
    try {
      const version = await request(`/v1/projects/${selectedProjectId}/task-plan/versions/${versionId}`);
      setSelectedTaskPlanVersion(version);
    } catch (err) { setError(`无法读取 Task Plan 历史版本：${err.message}`); }
    finally { setTaskPlanVersionLoading(false); }
  }

  async function approveTaskPlanVersion(versionId) {
    setTaskPlanBusy(true); setError("");
    try {
      await request(`/v1/projects/${selectedProjectId}/task-plan/versions/${versionId}/approve`, { method: "POST" });
      await refreshTaskPlan();
    } catch (err) { setError(`无法批准 Task Plan：${err.message}`); }
    finally { setTaskPlanBusy(false); }
  }

  async function generateTeamPlan() {
    if (!selectedProjectId) return;
    setTeamPlanBusy(true); setError("");
    try {
      const plan = await request(`/v1/projects/${selectedProjectId}/team-plan/analyze`, { method: "POST" });
      setTeamPlan(plan);
      const gaps = await request(`/v1/capability-requests?project_id=${encodeURIComponent(selectedProjectId)}`);
      setCapabilityGaps(Array.isArray(gaps) ? gaps : []);
    } catch (err) { setError(`无法生成团队方案：${err.message}`); }
    finally { setTeamPlanBusy(false); }
  }

  async function decideCapabilityGap(gapId, decision) {
    try {
      await request(`/v1/capability-requests/${gapId}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision, owner_note: "Reviewed by Product Owner." }) });
      const gaps = await request(`/v1/capability-requests?project_id=${encodeURIComponent(selectedProjectId)}`);
      setCapabilityGaps(Array.isArray(gaps) ? gaps : []);
    } catch (err) { setError(`无法更新能力申请：${err.message}`); }
  }

  async function approveTeamPlan() {
    try { const plan = await request(`/v1/projects/${selectedProjectId}/team-plan/approve`, { method: "POST" }); setTeamPlan(plan); }
    catch (err) { setError(`无法批准团队方案：${err.message}`); }
  }

  async function formProjectTeam() {
    if (!selectedProjectId || teamPlan?.status !== "owner_approved") return;
    setTeamFormationBusy(true); setError("");
    try {
      const team = await request(`/v1/projects/${selectedProjectId}/team`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: `${projectDetail?.name || "Project"} Team`, source_team_plan_id: teamPlan.team_plan_id }),
      });
      const candidates = new Map();
      (teamPlan.workstreams || []).forEach(stream => (stream.candidate_agents || []).forEach(agent => {
        if (agent.agent_id && agent.status === "ready") candidates.set(agent.agent_id, agent);
      }));
      const existingAgentIds = new Set((projectTeam?.members || []).filter(member => member.status === "active").map(member => member.agent_id));
      for (const agent of candidates.values()) {
        if (existingAgentIds.has(agent.agent_id)) continue;
        try {
          await request(`/v1/projects/${selectedProjectId}/team/members`, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ agent_id: agent.agent_id, role: "specialist", responsibilities: "Selected from the approved Team Plan", selection_rationale: `Approved Team Plan v${teamPlan.version}` }),
          });
        } catch (err) {
          if (!String(err.message || "").toLowerCase().includes("already")) throw err;
        }
      }
      const persisted = await request(`/v1/projects/${selectedProjectId}/team`);
      setProjectTeam(persisted);
      setNotice(`Team persisted: ${persisted.members?.length || 0} active members.`);
    } catch (err) { setError(`无法组建项目团队：${err.message}`); }
    finally { setTeamFormationBusy(false); }
  }

  async function initializeProjectPrompt() {
    if (!selectedProjectId) return;
    setPromptLoading(true); setError("");
    try {
      await request(`/v1/projects/${selectedProjectId}/prompt/initialize`, { method: "POST" });
      const [prompt, history] = await Promise.all([
        request(`/v1/projects/${selectedProjectId}/prompt`),
        request(`/v1/projects/${selectedProjectId}/prompt/versions`),
      ]);
      setProjectPrompt(prompt); setPromptDraft(prompt.content || "");
      setPromptVersions(Array.isArray(history) ? history : []);
    } catch (err) { setError(`无法初始化 Project Prompt：${err.message}`); }
    finally { setPromptLoading(false); }
  }

  async function openPromptVersion(version) {
    if (!selectedProjectId) return;
    setPromptModalLoading(true);
    setSelectedPromptVersion({ version, status: "loading" });
    try {
      const record = await request(`/v1/projects/${selectedProjectId}/prompt/versions/${version}`);
      const meta = promptVersions.find(item => Number(item.version) === Number(version)) || {};
      setSelectedPromptVersion({ ...meta, ...record, version: Number(version) });
      setPromptModalContent(record.content || "");
    } catch (err) {
      setSelectedPromptVersion(null);
      setError(`无法读取 Project Prompt v${version}：${err.message}`);
    } finally { setPromptModalLoading(false); }
  }

  async function savePromptModalVersion() {
    if (!selectedProjectId || !promptModalContent.trim()) return;
    setPromptModalSaving(true); setError("");
    try {
      const updated = await request(`/v1/projects/${selectedProjectId}/prompt`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: promptModalContent, change_summary: `Edited from version ${selectedPromptVersion?.version || "current"} in Project Prompt version dialog.` }),
      });
      setProjectPrompt(updated);
      setPromptDraft(updated.content || "");
      const versions = await request(`/v1/projects/${selectedProjectId}/prompt/versions`);
      setPromptVersions(Array.isArray(versions) ? versions : []);
      setSelectedPromptVersion({ version: updated.version, status: "pending_review", change_summary: "New candidate version created from the version dialog.", content: updated.content });
      setPromptModalContent(updated.content || "");
    } catch (err) { setError(`无法保存 Project Prompt：${err.message}`); }
    finally { setPromptModalSaving(false); }
  }

  async function activateProjectPrompt(version = null) {
    if (!selectedProjectId) return;
    const targetVersion = Number(version || projectPrompt?.version || 0);
    if (!targetVersion) return;
    const isSwitching = Number(targetVersion) !== Number(projectPrompt?.version);
    const confirmed = window.confirm(
      isSwitching
        ? `确认将 P4 Active 版本切换为 v${targetVersion}？当前 Active 版本将自动标记为 Superseded，所有 Agent 将统一使用 v${targetVersion}。`
        : `确认将 Project Prompt v${targetVersion} 设为 Active？激活后，该版本将作为该项目所有 Agent 的 P4 指令。`
    );
    if (!confirmed) return;
    try {
      const updated = await request(`/v1/projects/${selectedProjectId}/prompt/versions/${targetVersion}/activate`, { method: "POST" });
      setProjectPrompt(updated);
      setPromptDraft(updated.content || "");
      const versions = await request(`/v1/projects/${selectedProjectId}/prompt/versions`);
      setPromptVersions(Array.isArray(versions) ? versions : []);
      if (selectedPromptVersion) {
        const selectedMeta = (Array.isArray(versions) ? versions : []).find(item => Number(item.version) === Number(selectedPromptVersion.version)) || {};
        setSelectedPromptVersion(current => ({ ...current, ...selectedMeta, content: undefined }));
        const record = await request(`/v1/projects/${selectedProjectId}/prompt/versions/${selectedPromptVersion.version}`);
        setPromptModalContent(record.content || "");
      }
    } catch (err) { setError(`无法激活 Project Prompt：${err.message}`); }
  }

  async function addProjectKnowledge() {
    if (!selectedProjectId || !knowledgeTitle.trim() || !knowledgeContent.trim()) return;
    try {
      const item = await request(`/v1/projects/${selectedProjectId}/knowledge`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ knowledge_type: knowledgeType, title: knowledgeTitle, content: knowledgeContent, source_chat_id: selectedProjectChat?.id || null, status: "active" }) });
      setProjectKnowledge(current => [item, ...current]); setKnowledgeTitle(""); setKnowledgeContent("");
    } catch (err) { setError(`无法保存 Project Knowledge：${err.message}`); }
  }

  async function archiveProjectKnowledge(id) {
    try { await request(`/v1/projects/${selectedProjectId}/knowledge/${id}`, { method: "DELETE" }); setProjectKnowledge(current => current.filter(item => item.id !== id)); }
    catch (err) { setError(`无法归档 Project Knowledge：${err.message}`); }
  }

  async function approveProjectKnowledge(id) {
    try {
      const updated = await request(`/v1/projects/${selectedProjectId}/knowledge/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "active" }) });
      setProjectKnowledge(current => current.map(item => item.id === id ? updated : item));
    } catch (err) { setError(`无法确认 Project Knowledge：${err.message}`); }
  }

  async function createPromptRollback(version) {
    try {
      const candidate = await request(`/v1/projects/${selectedProjectId}/prompt/rollback/${version}`, { method: "POST" });
      setProjectPrompt(candidate); setPromptDraft(candidate.content || "");
      setPromptVersions(await request(`/v1/projects/${selectedProjectId}/prompt/versions`));
    } catch (err) { setError(`无法创建回滚版本：${err.message}`); }
  }

  const filtered = projects.filter((p) => {
    const haystack = `${p.name || ""} ${p.description || ""} ${p.objective || ""}`.toLowerCase();
    return haystack.includes(search.trim().toLowerCase()) && (statusFilter === "all" || projectDisplayStatus(p) === statusFilter);
  });

  if (selectedProjectId) return <div className="dashboard-page project-detail-dashboard-page">
    {error && <div className="project-error">{error}</div>}
    {detailLoading ? <section className="project-empty">Loading project details…</section> : projectDetail && <>
      <section className={`project-workspace-panel ${workspaceTab === "workspace" ? "is-chat-tab" : "is-project-tab"}`}>
        <div className="project-workspace-heading"><div className="project-status-heading"><div className="detail-section-label">PROJECT STATUS</div><div className="project-status-line"><span className={`status-pill ${projectStatusClass(projectDisplayStatus({ ...projectDetail, ...(executionOverview || {}) }))}`}>{projectStatusLabel(projectDisplayStatus({ ...projectDetail, ...(executionOverview || {}) }))}</span><small>Last updated: {projectDetail?.updated_at ? new Date(projectDetail.updated_at).toLocaleTimeString() : "—"}</small></div></div><div className="project-header-right">{workspaceTab === "workspace" && selectedProjectChat && <button type="button" className="quiet-button project-context-toggle" onClick={() => setShowProjectContext(value => !value)}>Chat Context {projectContextEstimate.toLocaleString()} / {projectContextBudget.toLocaleString()} <span className="context-count">{selectedProjectChat.messages?.length || 0}</span></button>}<span className="project-runtime-provider">Ollama local</span></div></div>
        {showProjectContext && selectedProjectChat && <div className="context-panel project-context-panel">
          <div className="context-panel-head"><div><strong>Context</strong><small>Current request context for this Project Chat.</small></div><button className="icon-button" onClick={() => setShowProjectContext(false)}>×</button></div>
          <div className="context-usage-block">
            <div className="context-usage-heading"><label>Estimated Input Budget</label><strong>{projectProjectedContextTokens.toLocaleString()} / {projectContextBudget.toLocaleString()} Tokens</strong></div>
            <div className="context-progress-track"><div className={`context-progress-fill ${projectProjectedContextPercent >= 90 ? "is-warning" : ""}`} style={{ width: `${projectProjectedContextPercent}%` }} /></div>
            <div className="context-progress-meta"><span>Estimated usage: {projectProjectedContextPercent}%</span><span>Remaining: {Math.max(0, projectContextBudget - projectProjectedContextTokens).toLocaleString()}</span></div>
            <div className="context-draft-estimate">Draft input: ~{projectDraftTokensEstimate.toLocaleString()} tokens (estimate)</div>
          </div>
          <div className="context-category-list">
            <div className="context-category-row"><span><i className="context-category-dot system-dot" />System Context</span><strong>{projectContextCategories.system_context_tokens?.toLocaleString?.() ?? "—"} tokens</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot project-dot" />Project Context</span><strong>{projectContextCategories.project_context_tokens?.toLocaleString?.() ?? "—"} tokens</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot dynamic-dot" />Session / Task Context (P5)</span><strong>{projectContextCategories.session_context_tokens?.toLocaleString?.() ?? "0"} tokens</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot dynamic-dot" />Current Chat Context</span><strong>{projectContextCategories.current_chat_context_tokens?.toLocaleString?.() ?? projectContextCategories.dynamic_context_tokens?.toLocaleString?.() ?? "—"} tokens</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot retrieved-dot" />Retrieved Context (other Chats)</span><strong>{projectContextCategories.retrieved_context_tokens?.toLocaleString?.() ?? "0"} tokens</strong></div>
          </div>
          <div className="context-grid">
            <div><label>Chat Messages</label><span>{selectedProjectChat.messages?.length || 0}</span></div>
            <div><label>Messages Sent</label><span>{projectContextReport?.messages_sent ?? "—"}</span></div>
            <div><label>Chat Summary</label><span>{projectContextReport?.summary_included ? "Used" : "Not used"}</span></div>
            <div><label>Cross-chat Memory</label><span>{projectContextReport?.cross_chat_context_included ? "Retrieved" : "Not retrieved"}</span></div>
            <div><label>Estimated Input Tokens</label><span>{projectContextReport?.estimated_request_tokens?.toLocaleString?.() ?? "—"}</span></div>
            <div><label>Actual Input Tokens</label><span>{projectContextReport?.actual_input_tokens?.toLocaleString?.() ?? "Not available"}</span></div>
            <div><label>Actual Output Tokens</label><span>{projectContextReport?.actual_output_tokens?.toLocaleString?.() ?? "Not available"}</span></div>
            <div><label>Application Budget</label><span>{projectContextBudget.toLocaleString()}</span></div>
          </div>
          <div className="context-compact-row"><div><strong>Compact to Minimum</strong><small>Summarize older messages and preserve the original chat history.</small></div><button className="primary-button compact-action" disabled={projectCompacting || !(selectedProjectChat.messages?.length)} onClick={compactProjectChat}>{projectCompacting ? "Compacting…" : "Compact to Minimum"}</button></div>
          {projectCompactionResult && <div className="context-compact-result"><strong>{projectCompactionResult.status === "already_minimized" ? "Context is already at minimum" : projectCompactionResult.status === "no_savings" ? "No further token reduction" : `Compaction complete · Summary V${projectCompactionResult.summary_version}`}</strong><span>{Number(projectCompactionResult.tokens_before || 0).toLocaleString()} → {Number(projectCompactionResult.tokens_after || 0).toLocaleString()} estimated tokens</span></div>}
        </div>}
        <div className="project-workspace-tabs">{[["workspace","Workspace"],["overview","Overview"],["execution","Execution"],["team","Team"],["prompt","Project Prompt"],["knowledge","Knowledge"]].map(([key,label]) => <button key={key} className={workspaceTab === key ? "active" : ""} onClick={() => setWorkspaceTab(key)}>{label}</button>)}</div>
        {["overview", "prompt", "knowledge"].includes(workspaceTab) && <div className="project-context-overview" aria-label="Project context overview">
          <div className="project-context-overview-title"><div><strong>Project Context</strong><small>Project-level knowledge and instructions · not a Chat request budget</small></div><span>PROJECT LEVEL</span></div>
          <div className="project-context-overview-metrics">
            <div><span>Project Prompt (P4)</span><strong>{Math.ceil(((projectPrompt?.content || "").length || 0) / 4).toLocaleString()} <small>est. tokens</small></strong><em>{projectPrompt?.active_version ? `Active v${projectPrompt.active_version}` : projectPrompt?.version ? `Candidate v${projectPrompt.version} · ${projectPrompt.status || "review"}` : "No active prompt"}</em></div>
            <div><span>Project Knowledge (P5)</span><strong>{Math.ceil(projectKnowledge.filter(item => item.status === "active").reduce((total, item) => total + (item.title || "").length + (item.content || "").length, 0) / 4).toLocaleString()} <small>est. tokens</small></strong><em>{projectKnowledge.filter(item => item.status === "active").length} active · {projectKnowledge.filter(item => item.status === "proposed").length} proposed items</em></div>
            <div><span>Project Knowledge Records</span><strong>{projectKnowledge.length.toLocaleString()} <small>items</small></strong><em>Active, proposed and archived records</em></div>
          </div>
        </div>}
        {workspaceTab === "workspace" && <div className="project-chat-workspace project-chat-workspace-live">
          <aside className="project-chat-list"><div className="project-chat-list-header"><div className="project-chat-list-heading"><strong>Chat List</strong><span>{projectChats.length}</span></div><button type="button" className="project-chat-create-button" onClick={createProjectChat} title="Create a new chat in this Project">＋ New Chat</button></div>
            {projectChats.length ? projectChats.map(chat => <div key={chat.id} role="button" tabIndex={0} className={`project-chat-list-item ${selectedProjectChat?.id === chat.id ? "current" : ""}`} onClick={() => selectProjectChat(chat.id)} onKeyDown={event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); selectProjectChat(chat.id); } }}>
              <div className="project-chat-open"><strong>{chat.is_pinned ? "◆ " : ""}{chat.title}</strong><small>{chat.message_count || 0} messages · {chat.updated_at ? new Date(chat.updated_at).toLocaleString() : "—"}</small></div>
              <details className="project-chat-more-menu" onClick={event => event.stopPropagation()}><summary title="More actions" onKeyDown={event => event.stopPropagation()}>···</summary><div className="project-chat-more-popover">
                <button onClick={event => { event.stopPropagation(); toggleProjectChatPin(chat); }}>{chat.is_pinned ? "Unpin" : "Pin"}</button>
                <button onClick={event => { event.stopPropagation(); renameProjectChat(chat); }}>Rename</button>
                <button className="danger" onClick={event => { event.stopPropagation(); deleteProjectChat(chat); }}>Delete</button>
              </div></details>
            </div>) : <div className="project-empty compact">No chats yet. Create a project chat to start.</div>}
          </aside>
          <section className="project-chat-window">
            {!selectedProjectChat ? <div className="project-chat-preview"><div className="project-chat-preview-icon">▤</div><strong>{projectChats.length ? "Select a chat to continue" : "No project chats yet"}</strong><p>Choose a chat from the list, or use New Chat on the left to start a conversation in this Project.</p></div> : <>
              <div className="project-chat-window-header"><div><strong>{selectedProjectChat.title}</strong><small>{selectedProjectChat.messages?.length || 0} messages · Project conversation</small></div></div>
              <div className="project-chat-messages" ref={projectChatMessagesRef}>{selectedProjectChat.loading ? <div className="project-chat-loading">Loading conversation…</div> : (selectedProjectChat.messages || []).filter(item => item.role !== "tool" && !(item.role === "assistant" && item.tool_calls?.length)).map((item, index) => <div key={`${item.created_at || index}-${index}`} className={`project-chat-message ${item.role}`}><div className="project-chat-message-role">{item.role === "assistant" ? "Local Agent" : "You"}</div><div className="project-chat-message-content"><MarkdownContent content={item.content} />{item.context_files?.length > 0 && <div className="message-attachments">{item.context_files.map(path => <a key={path} href={`${API}/attachments/download?path=${encodeURIComponent(path)}`} target="_blank" rel="noreferrer">▤ {path.split(/[\\/]/).pop()}</a>)}</div>}{item.streaming && <small> · Main Agent 正在生成…</small>}{item.failed && <small className="failed"> · Failed to send</small>}</div>{item.ui_confirmation?.kind === "initiation_package_confirmation" && <InitiationPackageCard confirmation={item.ui_confirmation} actions={item.ui_actions || []} busy={projectChatBusy} onAction={executeProjectChatAction}/>}{item.ui_confirmation?.kind === "proposal_confirmation" && <ProposalConfirmationCard confirmation={item.ui_confirmation} actions={item.ui_actions || []} busy={projectChatBusy} onAction={executeProjectChatAction} />}{!item.ui_confirmation && item.ui_actions?.length > 0 && <div className="chat-action-panel">{item.ui_actions.map((action, actionIndex) => <button key={`${action.type}-${actionIndex}`} className="chat-action-button" disabled={projectChatBusy} onClick={() => executeProjectChatAction(action)}>{action.label}</button>)}</div>}{item.artifacts?.length > 0 && <div className="chat-artifacts"><strong>Generated files</strong>{item.artifacts.map(artifact => <div className="chat-artifact" key={artifact.artifact_id}><div><b>{artifact.artifact_name}</b><small>{artifact.artifact_type?.toUpperCase()} · {Number(artifact.file_size || 0).toLocaleString()} bytes</small></div><a href={`http://127.0.0.1:8000${artifact.download_url}`} target="_blank" rel="noreferrer">Download</a></div>)}</div>}</div>)}{projectChatBusy && <div className="project-chat-typing">Main Agent is responding…</div>}</div>
              <form className="project-chat-composer" onSubmit={sendProjectChatMessage}>
                <input ref={projectChatFileInputRef} type="file" multiple hidden onChange={event => { uploadProjectChatAttachments(event.target.files); event.target.value = ""; }} />
                {projectChatAttachments.length > 0 && <div className="project-chat-attached-context">附件：{projectChatAttachments.map(item => <span key={item.path}>{item.filename || item.name || item.path.split(/[\\\\/]/).pop()} <button type="button" aria-label="移除附件" onClick={() => setProjectChatAttachments(current => current.filter(file => file.path !== item.path))}>×</button></span>)}</div>}
                <div className="project-chat-composer-row"><button type="button" className="project-chat-attach" onClick={() => projectChatFileInputRef.current?.click()} title="添加附件">＋ 附件</button><textarea value={projectChatDraft} onChange={event => setProjectChatDraft(event.target.value)} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); sendProjectChatMessage(); } }} placeholder="Message Main Agent about this Project…" rows={2} /><button type="submit" disabled={projectChatBusy || !projectChatDraft.trim()}>Send ↑</button></div>
              </form>
            </>}
          </section>
        </div>}
      </section>
      {workspaceTab === "overview" && <div className="project-overview-stack">
        <section className="project-detail-overview">
          <div className="project-overview-identity"><div><div className="detail-section-label">PROJECT OBJECTIVE</div><p className="project-objective">{projectDetail.objective || projectDetail.description || "No objective has been recorded."}</p>{projectDetail.description && projectDetail.objective && <p className="project-description">{projectDetail.description}</p>}</div><div className="project-overview-badges"><span className={`status-pill status-${projectDetail.status}`}>{projectStatusLabel(projectDetail.status)}</span><span className="status-pill">{projectDetail.status === "completed" ? "delivered" : (projectOverview?.lifecycle?.lifecycle_status?.replaceAll("_", " ") || "Lifecycle not recorded")}</span></div></div>
          <div className="project-detail-metrics"><div><span>Priority</span><strong>{projectDetail.priority || "—"}</strong></div><div><span>Tasks</span><strong>{projectOverview?.tasks?.total ?? projectDetail.task_count ?? projectTasks.length}</strong></div><div><span>Completed</span><strong>{projectOverview?.tasks?.by_status?.completed ?? projectDetail.completed_task_count ?? projectTasks.filter(t => t.status === "completed").length}</strong></div><div><span>Task Progress</span><strong>{projectDetail.task_progress ?? 0}%</strong></div></div>
          <div className="project-progress-track"><i style={{ width: `${Math.max(0, Math.min(100, projectDetail.task_progress || 0))}%` }} /></div>
          <div className="project-dates"><span>Baseline due <b>{projectDetail.baseline_due_date || "—"}</b></span><span>Current due <b>{projectDetail.current_due_date || "—"}</b></span><span>Forecast due <b>{projectDetail.forecast_due_date || "—"}</b></span></div>
        </section>
        <section className="project-overview-grid">
          <article className="project-overview-card"><div className="project-overview-card-title"><strong>Task Status</strong><span>{projectOverview?.tasks?.total ?? 0} total</span></div>{["not_started","in_progress","blocked","under_review","rework_required","completed","cancelled"].map(status => { const count = Number(projectOverview?.tasks?.by_status?.[status] || 0); return <div className="project-status-breakdown" key={status}><span>{taskStatusLabel(status)}</span><strong>{count}</strong></div>; })}</article>
          <article className="project-overview-card"><div className="project-overview-card-title"><strong>Project Resources</strong><span>Current records</span></div><div className="project-overview-stat"><strong>{Math.max(projectOverview?.team?.member_count ?? 0, projectOverview?.team?.assigned_specialist_count ?? 0)}</strong><span>Assigned specialists</span></div><div className="project-overview-stat"><strong>{projectOverview?.conversations?.chat_count ?? 0}</strong><span>Project conversations</span></div><div className="project-overview-stat"><strong>{Object.values(projectOverview?.execution_runs || {}).reduce((sum, value) => sum + Number(value || 0), 0)}</strong><span>Execution runs recorded</span></div>{projectOverview?.team && <small className="project-overview-muted">{projectOverview.team.name} · {projectOverview.team.status}</small>}</article>
          <article className="project-overview-card"><div className="project-overview-card-title"><strong>Planning & Milestones</strong><span>{projectOverview?.latest_task_plan ? `Plan v${projectOverview.latest_task_plan.version}` : "No task plan"}</span></div>{projectOverview?.latest_task_plan ? <><div className="project-overview-stat"><strong>{projectOverview.latest_task_plan.status}</strong><span>Latest task plan status</span></div><p className="project-overview-muted">{projectOverview.latest_task_plan.change_summary || "No change summary recorded."}</p></> : <p className="project-overview-muted">A task plan has not been recorded yet.</p>}{projectOverview?.milestones?.length > 0 ? <div className="project-overview-muted">{projectOverview.milestones.length} proposal milestone(s) in the approved baseline.</div> : <div className="project-overview-muted">No milestone records are linked to this project baseline.</div>}</article>
          <article className="project-overview-card"><div className="project-overview-card-title"><strong>Needs Attention</strong><span>{projectOverview?.pending_approvals?.length || 0}</span></div>{projectOverview?.pending_approvals?.length ? projectOverview.pending_approvals.map(item => <div className="project-overview-event" key={item.id}><strong>{item.subject_type.replaceAll("_", " ")}</strong><small>{item.created_at ? new Date(item.created_at).toLocaleString() : "Pending approval"}</small></div>) : <p className="project-overview-muted">No pending approvals associated with this project were found.</p>}</article>
          <article className="project-overview-card project-overview-events"><div className="project-overview-card-title"><strong>Recent Project Activity</strong><span>{projectOverview?.recent_events?.length || 0} events</span></div>{projectOverview?.recent_events?.length ? projectOverview.recent_events.map(event => <div className="project-overview-event" key={event.id}><strong>{String(event.action || "event").replaceAll(".", " · ").replaceAll("_", " ")}</strong><small>{event.actor_type || "system"} · {event.created_at ? new Date(event.created_at).toLocaleString() : ""}</small></div>) : <p className="project-overview-muted">No project activity has been recorded yet.</p>}</article>
        </section>
      </div>}
      {workspaceTab === "team" && <section className="project-task-section">
        <div className="section-title-row"><div><h2>Project Team</h2><p>Specialists assigned to this Project's Tasks. Updates automatically during execution; manage all Specialists on the Agents page.</p></div><button className="secondary-action" onClick={refreshExecutionOverview} disabled={executionBusy}>Refresh Team</button></div>
        <h3>Assigned Specialists</h3>
        {(projectTeam?.assigned_specialists || []).length ? <div className="project-task-table"><div className="project-task-row project-task-header"><span>Specialist</span><span>Role</span><span>Assigned Tasks</span><span>Agent Status</span></div>{projectTeam.assigned_specialists.map(agent => <div className="project-task-row" key={agent.agent_id}><div className="task-name-cell"><strong>{agent.agent_name}</strong><small>{agent.agent_id}</small></div><span>{agent.agent_role || "Specialist"}</span><span>{agent.assigned_task_count}<small>{agent.assigned_task_names || ""}</small></span><span>{agent.agent_status}</span></div>)}</div> : <div className="project-empty compact">No active Specialist task assignments have been persisted. Available Specialists are listed above; tasks will appear here only after the backend confirms their assignments.</div>}
        {projectTeam?.team && <><h3>Formal Team</h3><div className="project-team-persisted"><div className="section-title-row"><div><strong>{projectTeam.team.name}</strong><p>{projectTeam.members?.filter(member => member.status === "active").length || 0} active formal members</p></div><span className={`status-pill status-${projectTeam.team.status}`}>{projectTeam.team.status}</span></div>{(projectTeam.members || []).map(member => <div className="project-team-member" key={member.id}><strong>{member.agent_name || member.agent_id}</strong><span>{member.role}</span><small>{member.responsibilities || member.selection_rationale}</small><em>{member.status}</em></div>)}</div></>}
        {teamPlan && <><h3>Resource Analysis</h3><div className="project-prompt-meta">Plan v{teamPlan.version} · {teamPlan.status} · {teamPlan.analysis_method} · {teamPlan.model_used || "—"}</div>{teamPlan.project_summary && <p className="project-objective">{teamPlan.project_summary}</p>}{(teamPlan.capability_gaps || []).length > 0 && (teamPlan.capability_gaps || []).map(gap => <div className="project-error" key={gap.gap_id}><strong>{gap.gap_type}: {gap.required_capability}</strong><p>{gap.reason}</p><small>{gap.recommendation}</small></div>)}</>}
      </section>}
      {workspaceTab === "execution" && <section className="project-task-section project-execution-section">
        <div className="section-title-row"><div><h2>Execution</h2><p>Project progress, background runtime and the current Task Plan.</p></div><button className="secondary-action" onClick={refreshExecutionOverview} disabled={executionBusy}>Refresh</button></div>
        <section className="execution-overview-panel"><div className="execution-section-heading"><strong>Overview</strong><span>{executionOverview?.task_total ?? projectTasks.length} Tasks</span></div><div className="execution-kpi-grid"><div><strong>{executionOverview?.task_total ?? projectTasks.length}</strong><span>Total Tasks</span></div><div><strong>{executionOverview?.completed_tasks ?? 0}</strong><span>Completed</span></div><div><strong>{executionOverview?.task_counts?.in_progress ?? 0}</strong><span>In Progress</span></div><div><strong>{executionOverview?.task_counts?.not_started ?? 0}</strong><span>Pending</span></div></div><div className="execution-progress-meta"><span>Task Completion</span><strong>{executionOverview?.progress_percent ?? 0}%</strong></div><div className="execution-progress-track"><span style={{ width: `${Math.max(0, Math.min(100, Number(executionOverview?.progress_percent || 0)))}%` }} /></div></section>
        <section className="project-qa-panel"><div className="execution-section-heading"><strong>Project QA</strong><span>{(executionOverview?.qa_reviews || []).filter(item => !item.task_id).length} project-level reviews</span></div>{(executionOverview?.qa_reviews || []).filter(item => !item.task_id).length ? (executionOverview.qa_reviews.filter(item => !item.task_id).slice(0,4).map(item => <article className="project-qa-review-row" key={item.id}><div><strong>{item.test_level} · {item.status}</strong><small>{item.reviewer_name || "QA Agent"} · {item.created_at}</small></div><p>{item.summary || "No summary recorded."}</p></article>)) : <p className="runtime-monitor-note">No integration, system, regression or final delivery QA records yet.</p>}</section>
        <section className="runtime-monitor-panel"><div className="execution-section-heading"><strong>Runtime Monitor</strong><span className={`runtime-health ${executionOverview?.dispatch_worker_running ? "is-running" : "is-idle"}`}>{executionOverview?.dispatch_worker_running ? "Worker Running" : executionOverview?.latest_run?.status === "paused" ? "Paused" : executionOverview?.latest_run?.status === "failed" ? "Failed" : executionOverview?.active_run ? "Run Active" : "Idle"}</span></div><div className="runtime-monitor-grid"><div><span>Orchestrator</span><strong>{executionOverview?.dispatch_worker_running ? "Running" : executionOverview?.latest_run?.status === "paused" ? "Paused" : executionOverview?.latest_run?.status === "failed" ? "Failed" : executionOverview?.active_run ? "Active" : "Idle"}</strong></div><div><span>Active Execution Jobs</span><strong>{(executionOverview?.recent_executions || []).filter(item => ["queued", "starting", "running", "in_progress", "waiting", "retrying"].includes(String(item.execution_status).toLowerCase())).length}</strong></div><div><span>Agents Working</span><strong>{(projectTeam?.assigned_specialists || []).filter(agent => String(agent.agent_status).toLowerCase() === "busy").length}</strong></div><div><span>Queue / Pending Tasks</span><strong>{executionOverview?.task_counts?.not_started ?? 0}</strong></div><div><span>Model Runtime</span><strong>{executionOverview?.dispatch_worker_running ? "Worker may be invoking model" : "Not observed / idle"}</strong></div><div><span>Runtime Mode</span><strong>{executionOverview?.execution_mode === "single_model_serial" ? "Serial" : executionOverview?.execution_mode || "—"}</strong></div></div><p className="runtime-monitor-note">Runtime indicators are based on persisted execution state and worker availability. Model unloaded/idle does not by itself indicate failure.</p></section>
        {!executionOverview?.active_project_prompt && !["completed", "cancelled"].includes(projectDetail?.status) && <div className="project-error"><strong>Project Prompt (P4) is not active.</strong><p>The initial P4 baseline is activated automatically when the Product Owner starts execution.</p></div>}
        <div className="page-actions"><button className="primary-action" disabled={executionBusy || !executionOverview?.active_project_prompt || !["formal_project_approved", "execution_authorized", "in_progress"].includes(executionOverview?.lifecycle_status) || (executionOverview?.task_total > 0 && executionOverview?.completed_tasks === executionOverview?.task_total)} onClick={() => runExecutionAction(`/v1/projects/${selectedProjectId}/execution/start`)}>{executionBusy ? "Starting…" : executionOverview?.task_total > 0 && executionOverview?.completed_tasks === executionOverview?.task_total ? "Project Tasks Completed" : (executionOverview?.active_run || executionOverview?.latest_run?.status === "paused") ? "Continue Project Execution" : "Start Project Execution"}</button><span className="prototype-note">Background execution status refreshes automatically. Polling does not create activity logs.</span></div>
        <section className="task-plan-panel"><div className="task-plan-panel-heading"><div><h3>Task Plan</h3><small>Current plan · latest task baseline</small></div><button type="button" className="secondary-action" onClick={() => setShowPlanHistory(value => !value)}>{showPlanHistory ? "Hide Change History" : "Plan Change History"}</button></div>
          {showPlanHistory && <div className="task-plan-history-inline">{taskPlanVersions.length ? taskPlanVersions.map(version => <button type="button" className="task-plan-history-item" key={version.id} onClick={() => viewTaskPlanVersion(version.id)} disabled={taskPlanVersionLoading}><strong>Change {version.version}</strong><span>{version.created_at || ""}</span><small>{version.change_summary || version.status || "Plan updated"}</small></button>) : <p>No plan change history available.</p>}</div>}
          {taskPlanAnalysis && <div className="task-plan-analysis task-plan-analysis-compact"><span>Dependencies: {taskPlanAnalysis.dependency_count}</span><span>{taskPlanAnalysis.has_dependency_cycle ? "Dependency cycle detected" : "Dependency graph valid"}</span><span>{taskPlanAnalysis.unassigned_task_ids?.length || 0} unassigned</span></div>}
          {projectTasks.length ? <div className="project-task-table execution-task-table"><div className="project-task-row project-task-header"><span>Task</span><span>Assigned Agent</span><span>Start Time</span><span>End Time</span><span>Status</span></div>{projectTasks.map(task => <button type="button" className="project-task-row execution-task-row" key={task.id} onClick={() => { setSelectedExecutionTask(task); setTaskDetailTab("steps"); }}><div className="task-name-cell"><strong>{task.name}</strong><small>{task.description || task.completion_criteria}</small></div><span>{task.assigned_agent || "Unassigned"}</span><span>{task.actual_started_at || task.started_at || task.start_date || "—"}</span><span>{task.actual_completed_at || task.completed_at || task.end_date || "—"}</span><span className="task-status-stack"><span><i className={`task-status-dot task-${task.status}`} />{taskStatusLabel(task.status)}</span>{task.qa_required ? <small className={`qa-inline-status qa-${task.qa_status || "not_tested"}`}>QA: {String(task.qa_status || "not_tested").replaceAll("_", " ")}</small> : null}</span></button>)}</div> : <div className="project-empty compact">No Project Tasks have been persisted. Ask Main Agent to continue project preparation; task planning is handled through the Project conversation.</div>}
        </section>
      </section>}
      {selectedExecutionTask && <div className="task-plan-version-backdrop" role="presentation" onClick={() => setSelectedExecutionTask(null)}><section className="task-detail-modal" role="dialog" aria-modal="true" aria-label={`Task details: ${selectedExecutionTask.name}`} onClick={event => event.stopPropagation()}><header><div><span>TASK DETAIL</span><h2>{selectedExecutionTask.name}</h2><p>{selectedExecutionTask.assigned_agent || "Unassigned"} · {taskStatusLabel(selectedExecutionTask.status)}</p></div><button className="icon-button" onClick={() => setSelectedExecutionTask(null)} aria-label="Close">×</button></header><nav className="task-detail-tabs"><button className={taskDetailTab === "steps" ? "active" : ""} onClick={() => setTaskDetailTab("steps")}>Steps</button><button className={taskDetailTab === "jobs" ? "active" : ""} onClick={() => setTaskDetailTab("jobs")}>Execution Jobs</button><button className={taskDetailTab === "qa" ? "active" : ""} onClick={() => setTaskDetailTab("qa")}>QA &amp; Tests</button><button className={taskDetailTab === "results" ? "active" : ""} onClick={() => setTaskDetailTab("results")}>Results</button></nav><div className="task-detail-content">{taskDetailTab === "steps" && <><p>{selectedExecutionTask.description || selectedExecutionTask.completion_criteria || "No task step details have been recorded."}</p><dl><dt>Priority</dt><dd>{selectedExecutionTask.priority || "—"}</dd><dt>Start</dt><dd>{selectedExecutionTask.actual_started_at || selectedExecutionTask.started_at || selectedExecutionTask.start_date || "—"}</dd><dt>End</dt><dd>{selectedExecutionTask.actual_completed_at || selectedExecutionTask.completed_at || selectedExecutionTask.end_date || "—"}</dd></dl></>}{taskDetailTab === "jobs" && ((executionOverview?.recent_executions || []).filter(item => item.task_id === selectedExecutionTask.id).length ? (executionOverview.recent_executions.filter(item => item.task_id === selectedExecutionTask.id).map(item => <article className="task-detail-job" key={item.execution_id}><strong>Attempt {item.attempt_number} · {item.execution_status}</strong><small>{item.agent_id || "Agent unavailable"} · {item.started_at || "Start unknown"} · {item.completed_at || "Not completed"}</small>{item.error_message && <p className="project-error-text">{item.error_message}</p>}{item.result_text && <p>{item.result_text}</p>}</article>)) : <p>No Execution Jobs recorded for this Task.</p>)}{taskDetailTab === "qa" && <><div className="task-qa-summary"><strong>QA Status</strong><span className={`status-pill status-${selectedExecutionTask.qa_status || "not_tested"}`}>{String(selectedExecutionTask.qa_status || "not_tested").replaceAll("_", " ")}</span><p>Task execution and QA verification are tracked separately. An interrupted or failed latest Job cannot pass QA.</p></div>{((executionOverview?.qa_reviews || []).filter(item => item.task_id === selectedExecutionTask.id)).length ? (executionOverview.qa_reviews.filter(item => item.task_id === selectedExecutionTask.id).map(item => <article className="task-detail-job" key={item.id}><strong>{item.test_level} · {item.status}</strong><small>{item.reviewer_name || "QA reviewer unavailable"} · {item.created_at}</small><p>{item.summary || "No QA summary recorded."}</p>{(item.findings || []).map((finding, index) => <small key={index}>{finding}</small>)}</article>)) : <p>No QA test records have been recorded for this Task.</p>}</>}{taskDetailTab === "results" && <><p>{selectedExecutionTask.completion_criteria || "Completion criteria not specified."}</p>{(executionOverview?.recent_executions || []).filter(item => item.task_id === selectedExecutionTask.id).map(item => <article className="task-detail-job" key={item.execution_id}><strong>{item.review_status || item.execution_status}</strong><p>{item.result_text || item.error_message || "No result text recorded."}</p>{item.review_comment && <small>{item.review_comment}</small>}</article>)}</>}</div></section></div>}
      {selectedTaskPlanVersion && <div className="task-plan-version-backdrop" role="presentation" onClick={() => setSelectedTaskPlanVersion(null)}><section className="task-plan-version-modal" role="dialog" aria-modal="true" aria-label={`Task Plan version ${selectedTaskPlanVersion.version}`} onClick={event => event.stopPropagation()}><header><div><span>HISTORICAL TASK PLAN</span><h2>Version {selectedTaskPlanVersion.version}</h2><p>{selectedTaskPlanVersion.status} · {selectedTaskPlanVersion.created_at || ""}</p></div><button className="icon-button" onClick={() => setSelectedTaskPlanVersion(null)} aria-label="Close">×</button></header><div className="task-plan-version-summary">{selectedTaskPlanVersion.change_summary || "No change summary"}</div><div className="task-plan-version-content"><h3>Tasks ({selectedTaskPlanVersion.snapshot?.tasks?.length || 0})</h3>{(selectedTaskPlanVersion.snapshot?.tasks || []).map((task, index) => <article className="task-plan-history-task" key={task.id || index}><div><strong>{task.name || "Untitled task"}</strong><small>{task.description || task.completion_criteria || "No description recorded"}</small></div><span>{task.priority || "medium"}</span><span>{task.status || "not_started"}</span></article>)}<h3>Dependencies ({selectedTaskPlanVersion.snapshot?.dependencies?.length || 0})</h3>{(selectedTaskPlanVersion.snapshot?.dependencies || []).length ? (selectedTaskPlanVersion.snapshot.dependencies).map((edge, index) => { const tasks = selectedTaskPlanVersion.snapshot.tasks || []; const from = tasks.find(task => task.id === edge.task_id)?.name || edge.task_id; const to = tasks.find(task => task.id === edge.depends_on_task_id)?.name || edge.depends_on_task_id; return <div className="task-plan-history-dependency" key={edge.id || index}>{from} depends on {to}</div>; }) : <p className="task-plan-history-empty">No dependencies in this version.</p>}</div><footer><span>This is a read-only historical snapshot. It does not change the active task list.</span><button className="secondary-action" onClick={() => setSelectedTaskPlanVersion(null)}>Close</button></footer></section></div>}
      {workspaceTab === "prompt" && <section className="project-task-section project-prompt-section">
        <div className="section-title-row"><div><h2>Project Prompt (P4)</h2><p>此文件由 Project ID 唯一关联，并由该项目内所有 Agent 共享。</p></div><span className={`status-pill ${projectPrompt?.status === "active" ? "status-done" : "status-pending"}`}>{projectPrompt?.status || "Loading"}</span></div>
        {promptLoading ? <div className="project-empty compact">Loading Project Prompt…</div> : !projectPrompt ? <div className="project-empty compact"><p>此项目尚未初始化 Project Prompt。初始化只创建项目级 Prompt 草稿，不会调用模型。</p><button className="primary-action" onClick={initializeProjectPrompt}>Initialize Project Prompt</button></div> : <>
          <div className="project-prompt-meta">Project ID: {selectedProjectId} · Candidate version: {projectPrompt?.version || 0} · Active version: {projectPrompt?.active_version || "None"} · Status: {projectPrompt?.status || "missing"}</div>
          <div className="project-prompt-history project-prompt-history-list"><strong>Version history</strong><p className="project-prompt-history-hint">选择版本查看内容；编辑并保存会创建一个新的候选版本，不会改写历史版本。</p>{promptVersions.map(item => <button type="button" className={`project-prompt-version-row ${Number(item.version) === Number(projectPrompt?.active_version) ? "is-active-version" : ""}`} key={item.version} onClick={() => openPromptVersion(item.version)}><span className="project-prompt-version-name">v{item.version} · {item.status}{Number(item.version) === Number(projectPrompt?.active_version) ? " · CURRENT P4" : ""}</span><small>{item.change_summary || "—"}</small><span className="project-prompt-version-open">View / Edit →</span></button>)}</div>
          <div className="project-prompt-policy-note">Agents use the <strong>Active P4 version</strong>. A newer pending candidate does not replace the active prompt until Product Owner approval. If no version has ever been activated, the initial pending baseline is supplied with an explicit draft status.</div>
        </>}
      </section>}
      {selectedPromptVersion && <div className="task-plan-version-backdrop prompt-version-backdrop" role="presentation" onClick={() => setSelectedPromptVersion(null)}><section className="task-plan-version-modal prompt-version-modal" role="dialog" aria-modal="true" aria-label={`Project Prompt version ${selectedPromptVersion.version}`} onClick={event => event.stopPropagation()}><header><div><span>PROJECT PROMPT · P4</span><h2>Version {selectedPromptVersion.version}</h2><p>{selectedPromptVersion.status} · {selectedPromptVersion.created_at || ""}</p></div><button className="icon-button" onClick={() => setSelectedPromptVersion(null)} aria-label="Close">×</button></header><div className="prompt-version-modal-meta">{selectedPromptVersion.change_summary || "Project Prompt version content"} <span>{Number(selectedPromptVersion.version) === Number(projectPrompt?.active_version) ? "Active version" : Number(selectedPromptVersion.version) === Number(projectPrompt?.version) ? "Current candidate" : "Historical version"}</span></div><div className="prompt-version-modal-editor">{promptModalLoading ? <div className="project-empty">Loading version…</div> : <textarea value={promptModalContent} onChange={event => setPromptModalContent(event.target.value)} spellCheck={false} />}</div><footer><span>Saving creates a new candidate version. Existing versions remain immutable.</span><div className="prompt-version-modal-actions"><button className="secondary-action" onClick={() => setSelectedPromptVersion(null)}>Close</button><button className="secondary-action" onClick={savePromptModalVersion} disabled={promptModalLoading || promptModalSaving || !promptModalContent.trim()}>{promptModalSaving ? "Saving…" : "Save as New Version"}</button>{Number(selectedPromptVersion.version) !== Number(projectPrompt?.active_version) && <button className="primary-action" onClick={() => activateProjectPrompt(selectedPromptVersion.version)} disabled={promptModalLoading || promptModalSaving || !promptModalContent.trim()}>{Number(selectedPromptVersion.version) === Number(projectPrompt?.version) && selectedPromptVersion.status === "pending_review" ? "Approve & Activate" : "Set as Active P4"}</button>}</div></footer></section></div>}
      {workspaceTab === "knowledge" && <section className="project-task-section project-knowledge-section">
        <div className="section-title-row"><div><h2>Project Knowledge</h2><p>项目级持久知识，与 P4 指令和单个 Chat 历史分离。</p></div><span className="status-pill status-done">{projectKnowledge.filter(item => item.status === "active").length} active · {projectKnowledge.filter(item => item.status === "proposed").length} proposed</span></div>
        <div className="project-knowledge-form"><select value={knowledgeType} onChange={event => setKnowledgeType(event.target.value)}><option value="business">Business</option><option value="technical">Technical</option><option value="data">Data</option><option value="decision">Decision</option><option value="process">Process</option><option value="other">Other</option></select><input value={knowledgeTitle} onChange={event => setKnowledgeTitle(event.target.value)} placeholder="Knowledge title"/><textarea value={knowledgeContent} onChange={event => setKnowledgeContent(event.target.value)} placeholder="Record confirmed project knowledge, rationale, data characteristics or business rules…" rows={3}/><div className="page-actions"><button className="primary-action" onClick={addProjectKnowledge} disabled={!knowledgeTitle.trim() || !knowledgeContent.trim()}>Add Knowledge</button></div></div>
        {projectKnowledge.map(item => <article className="project-knowledge-item" key={item.id}><div><strong>{item.title}</strong><span className="status-pill">{item.knowledge_type}</span><span className={`status-pill ${item.status === "active" ? "status-done" : "status-pending"}`}>{item.status}</span></div><p>{item.content}</p><small>{item.source_chat_id ? `Source Chat: ${item.source_chat_id}` : "Manually recorded"} · Updated {item.updated_at || ""}</small>{item.status === "proposed" && <button className="secondary-action" onClick={() => approveProjectKnowledge(item.id)}>Confirm Knowledge</button>}<button className="secondary-action" onClick={() => archiveProjectKnowledge(item.id)}>Archive</button></article>)}
        {!projectKnowledge.length && <div className="project-empty compact">No Project Knowledge recorded.</div>}
      </section>}
    </>}
  </div>;

  return <div className="dashboard-page"><div className="page-heading"><div><div className="eyebrow">PROJECT MANAGEMENT</div><h1>Projects</h1><p>查询已正式立项的项目，并查看项目计划、任务和执行情况。</p></div><button className="secondary-action" onClick={loadProjects} disabled={loading}>↻ Refresh</button></div>
    <section className="project-search-panel"><div className="project-search-controls"><label className="project-search-input"><span>⌕</span><input value={search} onChange={e => setSearch(e.target.value)} placeholder="Search projects by name or objective…" /></label><select value={statusFilter} onChange={e => setStatusFilter(e.target.value)} aria-label="Filter projects by status"><option value="all">All statuses</option><option value="New">New</option><option value="Pending Approval">Pending Approval</option><option value="Ready to Start">Ready to Start</option><option value="Executing">Executing</option><option value="Paused">Paused</option><option value="Blocked">Blocked</option><option value="Failed">Failed</option><option value="Completed">Completed</option><option value="Archived">Archived</option></select></div>
      <div className="project-list-summary"><span>{filtered.length} project(s)</span><span>Only approved, formally created projects are listed here.</span></div>
      {error && <div className="project-error">{error}</div>}
      {loading ? <div className="project-empty">Loading projects…</div> : filtered.length ? <div className="project-list">{filtered.map(project => <button className="project-list-item" key={project.id} onClick={() => openProject(project.id)}><div className="project-list-main"><div className="project-list-title"><strong>{project.name}</strong><span className={`status-pill ${projectStatusClass(projectDisplayStatus(project))}`}>{projectDisplayStatus(project)}</span></div><p>{project.objective || project.description || "No project objective recorded."}</p><div className="project-list-meta"><span>Priority: <b>{project.priority || "—"}</b></span><span>Tasks: <b>{project.completed_task_count || 0}/{project.task_count || 0}</b></span><span>Team: <b>{project.team_count || 0}</b></span><span>Chats: <b>{project.chat_count || 0}</b></span><span>Updated: <b>{project.updated_at ? new Date(project.updated_at).toLocaleDateString() : "—"}</b></span></div></div><span className="project-open-indicator">View details →</span></button>)}</div> : <div className="project-empty"><div className="project-empty-icon">▤</div><strong>{projects.length ? "No matching projects" : "No projects yet"}</strong><p>{projects.length ? "Try changing the search term or status filter." : "Approved projects created by Main Agent will appear here. Start in Chat & Inquiry to discuss a project proposal."}</p></div>}
    </section>
  </div>;
}

function WorkspacePage({ files, workspace, renderTree, onUpload, onCreateFolder }) {
  return <div className="standard-page"><div className="page-heading"><div><div className="eyebrow">LOCAL FILES</div><h1>Workspace</h1><p>管理本地工作区文件和项目交付物。</p></div><div className="page-actions"><button className="secondary-action" onClick={onCreateFolder}>＋ New Folder</button><button className="primary-action" onClick={onUpload}>↑ Upload Files</button></div></div><section className="simple-panel workspace-page-panel"><div className="workspace-location">▰ {workspace}</div><div className="workspace-page-tree">{files.length ? renderTree(files) : <div className="workspace-empty">Workspace is empty</div>}</div></section></div>;
}

function CapabilitiesPage() {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => { request("/capabilities").then(data => setItems(data.capabilities || [])).catch(err => setError(err.message)).finally(() => setLoading(false)); }, []);
  const groups = ["Core", "Controlled", "Optional"];
  const statusLabel = status => status === "available" ? "Available" : status === "configuration_required" ? "Configuration required" : "Planned";
  return <div className="standard-page"><div className="page-heading"><div><div className="eyebrow">SYSTEM CAPABILITY CATALOG</div><h1>Capabilities</h1><p>Capability 定义 Agent 可以承担的业务工作；可用 Capability 可以继承其关联 Tools。具体 Tool 仍由 Tool Registry 管理。</p></div></div>
    {loading ? <div className="settings-info">Loading capabilities…</div> : groups.map(group => <section className="settings-card" key={group}><div className="service-line"><div><h2 style={{ margin: 0 }}>{group} Capabilities</h2><small>{group === "Optional" ? "尚未实现或尚未接入 Specialist Runtime，不可分配。" : "可以在 Agent Management 中分配给 Specialist Agents。"}</small></div></div>
      {items.filter(item => item.category === group).map(item => <div className="tool-list-row" key={item.capability_id}><div className="tool-list-main"><strong>{item.name}</strong><small>{item.description}</small><small>ID: {item.capability_id} · Risk: {item.risk_level || "—"}</small><small>Granted Tools: {(item.grants_tools || []).join(", ") || "None"}</small><small>{item.scope}</small></div><span className={`status-pill ${item.assignable ? "status-done" : "status-pending"}`}>{item.assignable ? "Assignable" : statusLabel(item.status)}</span></div>)}</section>)}
    {error && <div className="error-banner">{error}</div>}<p className="prototype-note">Capability assignment does not install Tools. It grants only the runtime permissions listed above. Direct Tool assignment remains a separate option in Agent Management. Explicit Deny overrides both.</p>
  </div>;
}

function SettingsPage({ models, modelsLoading, modelsError, onRefreshModels, projectSettings, projectPathDraft, setProjectPathDraft, updateProjectSettings, searchReady }) {
  const [selectedModel, setSelectedModel] = useState("");
  const [runtimeConfig, setRuntimeConfig] = useState(null);
  const [runtimeStatus, setRuntimeStatus] = useState(null);
  const [draft, setDraft] = useState(null);
  const [loadingRuntime, setLoadingRuntime] = useState(false);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const loadRuntime = useCallback(async (model) => {
    if (!model) return;
    setLoadingRuntime(true);
    setError("");
    setNotice("");
    try {
      const data = await request(`/ollama-runtime-config?model=${encodeURIComponent(model)}`);
      setRuntimeConfig(data);
      setRuntimeStatus(data.runtime);
      setDraft(data.config);
    } catch (err) {
      setError(err.message);
      setRuntimeConfig(null);
      setRuntimeStatus(null);
      setDraft(null);
    } finally {
      setLoadingRuntime(false);
    }
  }, []);

  function openModelConfig(model) {
    setSelectedModel(model);
    setDraft(null);
    setRuntimeConfig(null);
    setRuntimeStatus(null);
    loadRuntime(model);
  }

  async function saveRuntime(event) {
    event.preventDefault();
    if (!draft || !selectedModel) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const data = await request("/ollama-runtime-config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...draft,
          model: selectedModel,
          num_ctx: Number(draft.num_ctx),
          application_budget_tokens: Number(draft.application_budget_tokens),
          output_reserve_tokens: Number(draft.output_reserve_tokens),
          warning_threshold_percent: Number(draft.warning_threshold_percent),
          recovery_threshold_percent: Number(draft.recovery_threshold_percent),
          keep_alive: String(draft.keep_alive || "10m"),
          apply: true
        })
      });
      setRuntimeConfig(data);
      setRuntimeStatus(data.runtime);
      setDraft(data.config);
      if (data.runtime?.status === "applied") {
        setNotice("Configuration saved. Ollama runtime parameters verified.");
      } else if (data.runtime?.status === "verification_mismatch") {
        setNotice("Configuration saved, but actual runtime context does not match the target.");
      } else if (data.runtime?.status === "reload_failed") {
        setNotice("Configuration saved, but model reload failed.");
      } else {
        setNotice("Configuration saved; runtime verification is pending.");
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  const update = (key, value) => setDraft(current => ({ ...current, [key]: value }));
  const targetContext = Number(draft?.num_ctx || 0);
  const actualContext = Number(runtimeStatus?.actual_runtime_context || 0);
  const contextMismatch = Boolean(runtimeStatus?.loaded && actualContext && targetContext && actualContext !== targetContext);
  const runtimeLabel = contextMismatch ? "Context Mismatch" : (runtimeStatus?.status || (runtimeStatus?.loaded ? "Loaded" : "Not Loaded"));
  const runtimeTone = contextMismatch || ["verification_mismatch", "reload_failed", "verification_failed"].includes(runtimeStatus?.status) ? "status-pending" : runtimeStatus?.status === "applied" ? "status-done" : "status-pending";

  return <div className="standard-page">
    <div className="page-heading"><div><div className="eyebrow">CONFIGURATION</div><h1>Settings</h1><p>管理本地模型、Token 上下文预算、项目访问权限和系统连接。</p></div></div>
    <section className="settings-card">
      <div className="section-title-row"><div><h2>Installed Models</h2><p>本机已安装的 Ollama 模型。点击模型查看和配置独立运行参数。</p></div><button className="secondary-action" onClick={onRefreshModels} disabled={modelsLoading}>{modelsLoading ? "Refreshing…" : "Refresh models"}</button></div>
      <div className="model-inventory-list">
        {models.map(item => <button type="button" className="model-inventory-row model-inventory-button" key={item} onClick={() => openModelConfig(item)} aria-label={`Configure ${item}`}>
          <span className="model-inventory-dot"/><strong>{item}</strong><span className="model-inventory-status">Installed</span><span className="model-inventory-chevron">›</span>
        </button>)}
        {!models.length && <div className="settings-info">{modelsLoading ? "Loading installed Ollama models…" : "No local models detected."}</div>}
      </div>
      {modelsError && <div className="error-banner">{modelsError}</div>}
      <div className="settings-info">{models.length} local model(s) detected</div>
    </section>

    {selectedModel && <div className="runtime-modal-backdrop" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget && !saving) setSelectedModel(""); }}>
      <section className="runtime-modal" role="dialog" aria-modal="true" aria-labelledby="runtime-modal-title">
        <div className="runtime-modal-header">
          <div><h2 id="runtime-modal-title">Model &amp; Context</h2><p>Model Runtime Configuration</p></div>
          <button type="button" className="runtime-modal-close" onClick={() => setSelectedModel("")} disabled={saving} aria-label="Close">×</button>
        </div>
        {loadingRuntime ? <div className="settings-info">Loading {selectedModel} configuration…</div> : draft ? <form onSubmit={saveRuntime} className="context-settings-grid runtime-modal-form">
          <div className="runtime-model-name"><span>Model Name</span><strong>{selectedModel}</strong><small>该配置仅应用于此模型，不影响其他模型或 Agent 分配。</small></div>
          <label className="settings-field">Target Runtime Context<input type="number" min="2048" max="262144" step="1024" value={draft.num_ctx} onChange={e => update("num_ctx", e.target.value)}/></label>
          <label className="settings-field">Application Token Budget<input type="number" min="1024" step="256" value={draft.application_budget_tokens} onChange={e => update("application_budget_tokens", e.target.value)}/></label>
          <label className="settings-field">Output Token Reserve<input type="number" min="0" step="256" value={draft.output_reserve_tokens} onChange={e => update("output_reserve_tokens", e.target.value)}/></label>
          <label className="settings-field">Warning Threshold (%)<input type="number" min="51" max="95" value={draft.warning_threshold_percent} onChange={e => update("warning_threshold_percent", e.target.value)}/></label>
          <label className="settings-field">Recovery Threshold (%)<input type="number" min="50" max="94" value={draft.recovery_threshold_percent} onChange={e => update("recovery_threshold_percent", e.target.value)}/></label>
          <label className="settings-field">Keep Alive<input value={draft.keep_alive || "10m"} onChange={e => update("keep_alive", e.target.value)} placeholder="10m"/><small>例如 10m、5m 或 0（按 Ollama 支持的格式）。</small></label>
          <div className="runtime-status-panel">
            <h3>Runtime Status</h3>
            <div className="runtime-status-grid">
              <div><span>Target Context</span><strong>{targetContext ? targetContext.toLocaleString() : "—"}</strong></div>
              <div><span>Actual Runtime Context</span><strong>{actualContext ? actualContext.toLocaleString() : runtimeStatus?.status_source === "model_not_loaded" ? "Not loaded" : "Not verified"}</strong></div>
              <div><span>Runtime State</span><strong className={runtimeTone}>{runtimeLabel}</strong></div>
              <div><span>Assigned Agents</span><strong>Managed in Agent Management</strong></div>
            </div>
            <small>实际运行状态来自 Ollama /api/ps。保存后会按此模型的配置重新加载并验证。</small>
          </div>
          {notice && <div className={contextMismatch ? "error-banner" : "settings-success"}>{notice}</div>}
          {error && <div className="error-banner">{error}</div>}
          <div className="context-settings-actions"><button type="button" className="secondary-action" onClick={() => setSelectedModel("")} disabled={saving}>Cancel</button><button className="primary-action" type="submit" disabled={saving}>{saving ? "Saving & Applying…" : "Save & Apply"}</button></div>
        </form> : <div className="error-banner">{error || "Could not load this model's runtime configuration."}</div>}
      </section>
    </div>}

    <section className="settings-card"><h2>Project Access</h2><p>限制现有聊天文件工具可访问的项目目录。</p>{projectSettings ? <><label className="settings-field">Project root<input value={projectPathDraft} onChange={event => setProjectPathDraft(event.target.value)} /></label><button className="primary-action" onClick={() => updateProjectSettings({ project_root: projectPathDraft })}>Save project path</button><label className="settings-checkbox"><input type="checkbox" checked={projectSettings.read_enabled} onChange={event => updateProjectSettings({ read_enabled: event.target.checked })}/> Allow reading project files</label><label className="settings-checkbox"><input type="checkbox" checked={projectSettings.write_enabled} disabled={!projectSettings.read_enabled} onChange={event => updateProjectSettings({ write_enabled: event.target.checked })}/> Allow modifying project files</label></> : <div className="settings-info">Project access settings unavailable.</div>}</section>
    <section className="settings-card"><h2>Services</h2><div className="service-line"><span>Ollama</span><span className="status-pill status-done">Local service</span></div><div className="service-line"><span>Web search</span><span className={`status-pill ${searchReady ? "status-done" : "status-pending"}`}>{searchReady ? "Configured" : "Not configured"}</span></div></section>
  </div>;
}

function AgentManagementPage({ models, modelsLoading, modelsError, onRefreshModels }) {
  const blank = { display_name: "", description: "", category: "Data & Analytics", model: models[0] || "", capabilities: [], capability_notes: [], allowed_task_types: [], allowed_tools: [], denied_tools: [], enabled: true, role_prompt: "" };
  const [agents, setAgents] = useState([]);
  const [capabilityCatalog, setCapabilityCatalog] = useState([]);
  const [registeredTools, setRegisteredTools] = useState([]);
  const [mainAgent, setMainAgent] = useState({ model: "" });
  const [mainDraft, setMainDraft] = useState("");
  const [editing, setEditing] = useState(null);
  const [draft, setDraft] = useState(blank);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const categories = ["Data & Analytics", "Development", "Research", "Quality Assurance", "Operations", "Other"];

  async function load() {
    setLoading(true);
    try {
      const [data, capabilityData, toolData] = await Promise.all([request("/agents"), request("/capabilities"), request("/tools")]);
      setAgents(data.agents || []);
      setCapabilityCatalog(capabilityData.capabilities || []);
      setRegisteredTools(toolData.tools || []);
      setMainAgent(data.main_agent || { model: "" });
      setMainDraft(data.main_agent?.model || "");
    } catch (err) { setError(err.message); }
    finally { setLoading(false); }
  }
  useEffect(() => { load(); }, []);

  function startNew() {
    setEditing({ mode: "create", agentId: null, isCustom: true });
    setDraft({ ...blank, model: models[0] || "" });
    setError(""); setNotice("");
  }
  function startEdit(agent) {
    setEditing({ mode: "edit", agentId: agent.agent_id, isCustom: Boolean(agent.is_custom) });
    setDraft({
      display_name: agent.display_name || "", description: agent.description || "",
      category: agent.category && categories.includes(agent.category) ? agent.category : "Other",
      model: agent.model || models[0] || "",
      capabilities: (agent.capabilities || []).filter(value => capabilityCatalog.some(item => item.capability_id === value && item.assignable)),
      capability_notes: [...new Set([...(agent.capability_notes || []), ...(agent.capabilities || []).filter(value => !capabilityCatalog.some(item => item.capability_id === value))])],
      allowed_task_types: agent.allowed_task_types || [], allowed_tools: agent.allowed_tools || [], denied_tools: agent.denied_tools || [],
      enabled: Boolean(agent.enabled), role_prompt: agent.role_prompt || ""
    });
    setError(""); setNotice("");
  }
  function closeEditor() { setEditing(null); setDraft({ ...blank, model: models[0] || "" }); setError(""); }
  async function saveMainModel() {
    setSaving(true); setError(""); setNotice("");
    try {
      const data = await request("/agents/main", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ model: mainDraft }) });
      setMainAgent(data.main_agent); setNotice("Main Agent model updated.");
    } catch (err) { setError(err.message); }
    finally { setSaving(false); }
  }
  async function saveAgent(event) {
    event.preventDefault(); setSaving(true); setError(""); setNotice("");
    try {
      if (!models.includes(draft.model)) throw new Error("Please select an installed Ollama model.");
      const path = editing.mode === "create" ? "/agents" : `/agents/${editing.agentId}`;
      const method = editing.mode === "create" ? "POST" : "PUT";
      const data = await request(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(draft) });
      setNotice(editing.mode === "create" ? "Specialist Agent created." : "Agent updated.");
      setEditing(null); await load();
    } catch (err) { setError(err.message); }
    finally { setSaving(false); }
  }
  async function toggleAgent(agent) {
    try {
      await request(`/agents/${agent.agent_id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({
        display_name: agent.display_name, description: agent.description || "", category: agent.category || "Other",
        model: agent.model || models[0] || "", capabilities: agent.capabilities || [],
        allowed_task_types: agent.allowed_task_types || [], allowed_tools: agent.allowed_tools || [],
        denied_tools: agent.denied_tools || [], capability_notes: agent.capability_notes || [],
        enabled: !agent.enabled, role_prompt: agent.role_prompt || ""
      }) });
      await load();
    } catch (err) { setError(err.message); }
  }
  async function deleteAgent(agent) {
    const warning = agent.is_custom
      ? `Delete custom Agent “${agent.display_name}”? Its custom configuration will be removed.`
      : `Permanently delete predefined Agent “${agent.display_name}” and its Markdown role file? This cannot be undone.`;
    if (!window.confirm(warning)) return;
    try { await request(`/agents/${agent.agent_id}`, { method: "DELETE" }); setNotice("Agent permanently deleted."); await load(); }
    catch (err) { setError(err.message); }
  }
  const grouped = agents.reduce((acc, agent) => {
    const category = agent.is_custom ? (agent.category || "Other") : (agent.category || (agent.agent_id === "sql_agent" || agent.agent_id === "data_analyst" ? "Data & Analytics" : agent.agent_id === "developer" ? "Development" : agent.agent_id === "qa_agent" ? "Quality Assurance" : "Research"));
    (acc[category] ||= []).push(agent); return acc;
  }, {});
  const inheritedToolNames = [...new Set(capabilityCatalog.filter(item => (draft.capabilities || []).includes(item.capability_id)).flatMap(item => item.grants_tools || []))];
  const effectiveAdditionalTools = [...new Set([...inheritedToolNames, ...(draft.allowed_tools || [])])].filter(name => !(draft.denied_tools || []).includes(name));

  return <div className="standard-page">
    <div className="page-heading"><div><div className="eyebrow">TEAM CONFIGURATION</div><h1>Agent Management</h1><p>管理 Main Agent 和 Specialist Agents。Main Agent 负责规划与调度，Specialist 由 Main Agent 按任务动态选择。</p></div><div className="page-actions"><button className="secondary-action" onClick={onRefreshModels} disabled={modelsLoading}>{modelsLoading ? "Loading models…" : "Refresh models"}</button><button className="primary-action" onClick={startNew}>＋ Add Specialist</button></div></div>
    <section className="settings-card agent-main-card">
      <div className="service-line"><div><h2 style={{ margin: 0 }}>Main Agent</h2><small>System-defined · Team Lead · Cannot be deleted</small></div><span className="status-pill status-done">Core Agent</span></div>
      <p>Main Agent 是系统预定义的核心 Agent，负责理解用户需求、规划任务、选择 Specialist、调用工具和审核结果。</p>
      <div className="agent-main-model"><label className="settings-field">Execution Model<select value={mainDraft} onChange={e => setMainDraft(e.target.value)}><option value="" disabled>Select installed model</option>{mainDraft && !models.includes(mainDraft) && <option value={mainDraft} disabled>{mainDraft} (not installed)</option>}{models.map(model => <option key={model} value={model}>{model}</option>)}</select></label><button className="primary-action" disabled={saving || !mainDraft || mainDraft === mainAgent.model} onClick={saveMainModel}>{saving ? "Saving…" : "Save Model"}</button></div>
      <div className="settings-info">Current model: {mainAgent.model || "Not configured"}. The Main Agent model is independent of Specialist model assignments.</div>{modelsError && <div className="error-banner">{modelsError}</div>}
    </section>

    <section className="settings-card">
      <div className="service-line"><div><h2 style={{ margin: 0 }}>Specialist Agents</h2><small>Predefined and custom specialist roles</small></div><span className="status-pill">{agents.length} Agents</span></div>
      {loading ? <div className="settings-info">Loading agents…</div> : agents.length ? Object.entries(grouped).map(([category, items]) => <div className="agent-category-group" key={category}>
        <div className="agent-category-heading">{category} <span>{items.length}</span></div>
        {items.map(agent => <div className="agent-list-row" key={agent.agent_id}>
          <div className="agent-list-main"><strong>{agent.display_name}</strong><small>{agent.description || (agent.capabilities || []).slice(0, 3).join(" · ") || "Specialist role"}</small><small>{agent.model || "Model not configured"} · {agent.is_custom ? "Custom Agent" : "Predefined Agent"}</small></div>
          <span className={`status-pill ${agent.enabled ? "status-done" : "status-pending"}`}>{agent.enabled ? "Enabled" : "Disabled"}</span>
          <button className="secondary-action" onClick={() => startEdit(agent)}>Edit</button>
          <button className="secondary-action" onClick={() => toggleAgent(agent)}>{agent.enabled ? "Disable" : "Enable"}</button>
          <button className="secondary-action danger-action" onClick={() => deleteAgent(agent)}>Delete</button>
        </div>)}
      </div>) : <div className="settings-info">No Specialist Agents registered.</div>}
    </section>


    {editing && <div className="runtime-modal-backdrop agent-modal-backdrop" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget && !saving) closeEditor(); }}>
      <section className="runtime-modal agent-editor-modal" role="dialog" aria-modal="true" aria-labelledby="agent-editor-title">
        <div className="runtime-modal-header agent-editor-header"><div><div className="eyebrow">SPECIALIST CONFIGURATION</div><h2 id="agent-editor-title">{editing.mode === "create" ? "Add Specialist Agent" : `Edit ${draft.display_name}`}</h2><p>{editing.mode === "create" ? "Configure the Agent identity, runtime, capabilities and permissions." : editing.isCustom ? "Update this Specialist Agent's configuration." : "Predefined Agent · Identity is protected"}</p></div><button type="button" className="runtime-modal-close" onClick={closeEditor} disabled={saving} aria-label="Close">×</button></div>
        <form onSubmit={saveAgent} className="tool-editor-grid agent-modal-form">
          <label className="settings-field">Agent name *<input required maxLength={80} value={draft.display_name} onChange={e => setDraft({ ...draft, display_name: e.target.value })} placeholder="e.g. Document Analyst" /></label>
          <label className="settings-field">Category<select value={draft.category} onChange={e => setDraft({ ...draft, category: e.target.value })}>{categories.map(category => <option key={category}>{category}</option>)}</select></label>
          <label className="settings-field tool-field-wide">Description<textarea rows={2} maxLength={500} value={draft.description} onChange={e => setDraft({ ...draft, description: e.target.value })} placeholder="What responsibilities does this Agent handle?" /></label>
          <label className="settings-field">Execution model *<select required value={draft.model} onChange={e => setDraft({ ...draft, model: e.target.value })}><option value="" disabled>Select installed model</option>{models.map(model => <option key={model} value={model}>{model}</option>)}</select></label>
          <label className="settings-field">Status<select value={draft.enabled ? "enabled" : "disabled"} onChange={e => setDraft({ ...draft, enabled: e.target.value === "enabled" })}><option value="enabled">Enabled</option><option value="disabled">Disabled</option></select></label>
          <section className="agent-form-section tool-field-wide"><div className="agent-section-heading"><div><h3>Assigned Capabilities</h3><p>选择 Agent 可以承担的业务工作。Capability 会自动继承对应 Tools；未实现的能力不可分配。</p></div><span className="agent-selection-count">{(draft.capabilities || []).length} selected</span></div><AgentCapabilityAssignments catalog={capabilityCatalog} agent={draft} onChange={capabilities => setDraft({ ...draft, capabilities })} /></section>
          <label className="settings-field tool-field-wide">Additional descriptive skills <small>仅用于 Main Agent 匹配任务，不授予工具权限。</small><input value={(draft.capability_notes || []).join(", ")} onChange={e => setDraft({ ...draft, capability_notes: e.target.value.split(",").map(v => v.trim()).filter(Boolean) })} placeholder="OCR, document parsing, text extraction" /></label>
          <label className="settings-field tool-field-wide">Supported task types <small>Main Agent uses these as routing guidance.</small><input value={(draft.allowed_task_types || []).join(", ")} onChange={e => setDraft({ ...draft, allowed_task_types: e.target.value.split(",").map(v => v.trim()).filter(Boolean) })} placeholder="Data profiling, CSV export" /></label>
          <section className="agent-form-section tool-field-wide"><div className="agent-section-heading"><div><h3>Direct Tool Assignment</h3><p>独立于 Capability 的额外工具授权。Explicit Deny 优先于继承授权和直接授权。</p></div></div><AgentToolPermissions tools={registeredTools} agent={draft} onChange={allowed_tools => setDraft({ ...draft, allowed_tools })} deniedTools={draft.denied_tools || []} onDeniedChange={denied_tools => setDraft({ ...draft, denied_tools })} /></section>
          <section className="agent-permission-summary tool-field-wide"><div className="agent-section-heading"><div><h3>Effective Permissions</h3><p>最终权限 = (Capability Tools ∪ Direct Tools) − Denied Tools</p></div></div><div className="agent-permission-summary-grid"><div><span>Inherited</span><strong>{inheritedToolNames.join(", ") || "None"}</strong></div><div><span>Direct grants</span><strong>{(draft.allowed_tools || []).join(", ") || "None"}</strong></div><div><span>Explicit deny</span><strong>{(draft.denied_tools || []).join(", ") || "None"}</strong></div><div><span>Effective tools</span><strong>{effectiveAdditionalTools.join(", ") || "None"}</strong></div></div></section>
          <label className="settings-field tool-field-wide agent-prompt-field">Role Instructions (P2) *<textarea required rows={12} value={draft.role_prompt || ""} onChange={e => setDraft({ ...draft, role_prompt: e.target.value })} placeholder="Define the Agent's role, responsibilities, working principles and output requirements." /><small>这里编辑的内容会保存为该 Agent 实际使用的 Role Prompt。</small></label>
          {error && <div className="error-banner tool-field-wide">{error}</div>}
          <div className="agent-modal-footer tool-field-wide">{error && <div className="error-banner">{error}</div>}<div className="page-actions"><button type="button" className="secondary-action" onClick={closeEditor} disabled={saving}>Cancel</button><button className="primary-action" disabled={saving || !models.length}>{saving ? "Saving…" : editing.mode === "create" ? "Create Agent" : "Save Changes"}</button></div></div>
        </form>
      </section>
    </div>}
    {error && <div className="error-banner">{error}</div>}{notice && <div className="settings-info">{notice}</div>}
    {!models.length && !modelsError && <div className="settings-info">{modelsLoading ? "Loading installed Ollama models…" : "No installed Ollama models detected."}</div>}
  </div>;
}

function AgentCapabilityAssignments({ catalog, agent, onChange }) {
  const selected = agent.capabilities || [];
  const toggle = (id, checked) => onChange(checked ? [...new Set([...selected, id])] : selected.filter(value => value !== id));
  return <div className="agent-capability-grid">
    {catalog.filter(item => item.assignable).map(item => <label className={`agent-permission-card ${selected.includes(item.capability_id) ? "selected" : ""}`} key={item.capability_id}>
      <input type="checkbox" checked={selected.includes(item.capability_id)} onChange={event => toggle(item.capability_id, event.target.checked)}/>
      <span className="agent-permission-card-content"><span className="agent-permission-card-title">{item.name}<span className={`agent-risk risk-${String(item.risk_level || "low").toLowerCase()}`}>{item.risk_level || "Low"} risk</span></span><small>{item.description}</small><span className="agent-grants-line">Tools: {(item.grants_tools || []).join(", ") || "No additional tools"}</span></span>
    </label>)}
    {catalog.some(item => !item.assignable) && <div className="agent-planned-note">Planned capabilities are visible in System Capabilities but cannot be assigned until their runtime implementation is available.</div>}
    {!catalog.some(item => item.assignable) && <div className="settings-info">No assignable capabilities are currently available.</div>}
  </div>;
}

function AgentToolPermissions({ tools, agent, onChange, deniedTools, onDeniedChange }) {
  const selected = agent.allowed_tools || [];
  const denied = deniedTools || [];
  const toggle = (name, checked) => onChange(checked ? [...new Set([...selected, name])] : selected.filter(value => value !== name));
  const toggleDenied = (name, checked) => onDeniedChange(checked ? [...new Set([...denied, name])] : denied.filter(value => value !== name));
  const systemTools = [
    { name: "sqlite_modify", label: "SQLite Modify", description: "INSERT / UPDATE / DELETE / DDL", risk: "High" },
    { name: "workspace_modify", label: "Workspace Modify", description: "Create / write / copy / move / rename in authorised workspace", risk: "Medium" },
  ];
  const allToolNames = [...new Set(["sqlite_query", "workspace_list", "workspace_read", ...systemTools.map(item => item.name), ...tools.map(item => item.function_name)])];
  const ToolCard = ({ name, label, description, risk, checked, disabled, onToggle, mode }) => <label className={`agent-tool-card ${checked ? "selected" : ""} ${mode === "deny" ? "deny-card" : ""}`}>
    <input type="checkbox" checked={checked} disabled={disabled} onChange={event => onToggle(name, event.target.checked)}/><span className="agent-tool-card-copy"><strong>{label || name}</strong><small>{description || (mode === "deny" ? "Deny this tool for this Agent" : "Enabled · Direct grant")}</small></span>{risk && <span className={`agent-risk risk-${risk.toLowerCase()}`}>{risk}</span>}
  </label>;
  return <div className="agent-tool-permission-groups">
    <div className="agent-tool-group"><div className="agent-tool-group-heading"><strong>Direct grants</strong><span>{selected.length} selected</span></div><div className="agent-tool-card-grid">
      {systemTools.map(item => <ToolCard key={item.name} {...item} checked={selected.includes(item.name)} onToggle={toggle} />)}
      {tools.map(tool => <ToolCard key={tool.tool_id} name={tool.function_name} label={tool.name} description={tool.enabled ? "Enabled · Direct grant" : "Disabled · Enable in Tool Management first"} checked={selected.includes(tool.function_name)} disabled={!tool.enabled} onToggle={toggle} />)}
      {!tools.length && <div className="agent-tool-empty">No custom tools registered.</div>}
    </div></div>
    <div className="agent-tool-group agent-deny-group"><div className="agent-tool-group-heading"><div><strong>Explicit Deny</strong><small>拒绝规则优先于 Capability 继承和 Direct Grant。</small></div><span>{denied.length} denied</span></div><div className="agent-tool-card-grid">
      {allToolNames.map(name => <ToolCard key={`deny-${name}`} name={name} checked={denied.includes(name)} onToggle={toggleDenied} mode="deny" />)}
    </div></div>
  </div>;
}

function ToolManagementPage() {
  const empty = { name: "", description: "", category: "search", endpoint: "", method: "GET", parameters: {}, required: [], credential_env: "" };
  const [tools, setTools] = useState([]);
  const [draft, setDraft] = useState(empty);
  const [editingId, setEditingId] = useState(null);
  const [parametersText, setParametersText] = useState("{}");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  async function load() { setLoading(true); try { const data = await request("/tools"); setTools(data.tools || []); } catch (err) { setError(err.message); } finally { setLoading(false); } }
  useEffect(() => { load(); }, []);
  function startEdit(tool) { setEditingId(tool.tool_id); setDraft({ name: tool.name, description: tool.description, category: tool.category, endpoint: tool.endpoint, method: tool.method, parameters: tool.parameters || {}, required: tool.required || [], credential_env: tool.credential_env || "" }); setParametersText(JSON.stringify(tool.parameters || {}, null, 2)); setError(""); setNotice(""); }
  function startNew() { setEditingId(null); setDraft(empty); setParametersText("{}"); setError(""); setNotice(""); }
  async function save(event) {
    event.preventDefault(); setSaving(true); setError(""); setNotice("");
    try {
      const parameters = JSON.parse(parametersText || "{}");
      if (!parameters || Array.isArray(parameters) || typeof parameters !== "object") throw new Error("Parameters must be a JSON object.");
      const payload = { ...draft, parameters };
      const saved = await request(editingId ? `/tools/${editingId}` : "/tools", { method: editingId ? "PUT" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      setNotice(editingId ? "Tool updated." : "Tool registered. It is disabled until you enable it."); setDraft(empty); setEditingId(null); await load();
    } catch (err) { setError(err.message); }
    finally { setSaving(false); }
  }
  async function toggle(tool) { try { await request(`/tools/${tool.tool_id}/status`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled: !tool.enabled }) }); await load(); } catch (err) { setError(err.message); } }
  async function remove(tool) { if (!window.confirm(`Delete ${tool.name}?`)) return; try { await request(`/tools/${tool.tool_id}`, { method: "DELETE" }); await load(); setNotice("Tool deleted."); } catch (err) { setError(err.message); } }
  return <div className="standard-page">
    <div className="page-heading"><div><div className="eyebrow">TOOL REGISTRY</div><h1>Tool Management</h1><p>注册和管理可配置的 HTTPS API Tools。系统自动生成 ID；新增工具默认停用。</p></div><button className="primary-action" onClick={startNew}>＋ Add Tool</button></div>
    <section className="settings-card"><h2>Registered API Tools</h2><p>这些工具由后端 Registry 管理。启用后，Main Agent 在 Tool Query 类型的请求中可以调用。</p>{loading ? <div className="settings-info">Loading…</div> : tools.length ? tools.map(tool => <div className="tool-list-row" key={tool.tool_id}><div className="tool-list-main"><strong>{tool.name}</strong><small>{tool.category} · {tool.method} · {tool.endpoint}</small><small>ID: {tool.tool_id} · v{tool.version}</small></div><span className={`status-pill ${tool.enabled ? "status-done" : "status-pending"}`}>{tool.enabled ? "Enabled" : "Disabled"}</span><button className="secondary-action" onClick={() => startEdit(tool)}>Edit</button><button className="secondary-action" onClick={() => toggle(tool)}>{tool.enabled ? "Disable" : "Enable"}</button><button className="secondary-action danger-action" onClick={() => remove(tool)}>Delete</button></div>) : <div className="settings-info">No API Tools registered.</div>}</section>
    <section className="settings-card"><h2>{editingId ? "Edit Tool" : "Add API Tool"}</h2><p>只填写业务配置。Tool ID、版本和时间戳由系统生成。Credential 仅填写环境变量名称，不填写 Secret 本身。</p><form onSubmit={save} className="tool-editor-grid">
      <label className="settings-field">Tool name *<input required maxLength={80} value={draft.name} onChange={e => setDraft({ ...draft, name: e.target.value })} placeholder="e.g. Web Search"/></label>
      <label className="settings-field">Category<select value={draft.category} onChange={e => setDraft({ ...draft, category: e.target.value })}><option value="search">Search</option><option value="database">Database</option><option value="file">File System</option><option value="code">Code Execution</option><option value="api">API Integration</option><option value="other">Other</option></select></label>
      <label className="settings-field tool-field-wide">Description *<textarea required maxLength={500} rows={2} value={draft.description} onChange={e => setDraft({ ...draft, description: e.target.value })} placeholder="What does this tool do?"/></label>
      <label className="settings-field tool-field-wide">HTTPS API Endpoint *<input required type="url" value={draft.endpoint} onChange={e => setDraft({ ...draft, endpoint: e.target.value })} placeholder="https://api.example.com/v1/search"/></label>
      <label className="settings-field">HTTP Method<select value={draft.method} onChange={e => setDraft({ ...draft, method: e.target.value })}><option>GET</option><option>POST</option></select></label>
      <label className="settings-field">Credential environment variable<input value={draft.credential_env} onChange={e => setDraft({ ...draft, credential_env: e.target.value.toUpperCase() })} placeholder="e.g. SEARCH_API_KEY"/></label>
      <label className="settings-field tool-field-wide">Input parameters (JSON Schema properties)<textarea rows={5} spellCheck={false} value={parametersText} onChange={e => setParametersText(e.target.value)} placeholder={'{ "query": { "type": "string", "description": "Search query" } }'}/></label>
      <label className="settings-field tool-field-wide">Required parameters (comma separated)<input value={draft.required.join(", ")} onChange={e => setDraft({ ...draft, required: e.target.value.split(",").map(v => v.trim()).filter(Boolean) })} placeholder="query"/></label>
      <div className="tool-field-wide page-actions"><button className="primary-action" disabled={saving}>{saving ? "Saving…" : editingId ? "Save Changes" : "Register Tool"}</button><button type="button" className="secondary-action" onClick={startNew}>Clear</button></div>
    </form></section>
    {error && <div className="error-banner">{error}</div>}{notice && <div className="settings-info">{notice}</div>}
    <p className="prototype-note">当前版本只支持配置 HTTPS API，不支持下载安装第三方代码。Endpoint 必须解析到公网地址；localhost、内网地址和重定向请求会被拒绝。Credential Secret 仍由 .env 提供，本页面不会存储或显示 Secret。</p>
  </div>;
}

function fileGlyph(extension) {
  if ([".md", ".txt"].includes(extension)) return "▤";
  if ([".py", ".js", ".json"].includes(extension)) return "⌘";
  return "▧";
}

export default App;
