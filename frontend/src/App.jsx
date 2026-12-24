import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import PromptsPage from "./PromptsPage.jsx";
import { expandInlineMath, extractInlineMath, mathBlockOpener, renderTex } from "./markdownMath.jsx";
import { tx, setUiLanguage, uiIsZh, enumText, statusText } from "./i18n.js";
import ToolManagementPage from "./ToolsPage.jsx";
import { formatLocalClock, formatLocalDate, formatLocalTime, setDisplayTimeZone } from "./timeFormat.js";

const API = "http://127.0.0.1:8000/api";
// V2.22.8.0: images and PDFs enter a chat turn as their recognised text.
const isVisualAttachment = name => /\.(png|jpe?g|heic|heif|tiff?|bmp|webp|gif|pdf)$/i.test(String(name || ""));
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

// V2.22.11.1: a validation error (HTTP 422) carries a list, which showed as "[object Object]".
function errorDetail(detail) {
  if (!detail) return "";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const fields = detail.map(item => (item?.loc || []).filter(part => part !== "body").join(".")).filter(Boolean);
    return tx("请求参数不正确", "Invalid request") + (fields.length ? `${tx("：", ": ")}${[...new Set(fields)].join(", ")}` : "");
  }
  return typeof detail === "object" ? (detail.message || JSON.stringify(detail)) : String(detail);
}

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(`${API}${path}`, options);
  } catch (error) {
    if (error instanceof TypeError) {
      throw new Error(tx(`无法连接 LocalAgent 后端（${API}）。请确认后端服务正在运行，并检查端口 8000。原始错误：${error.message}`, `Cannot reach the LocalAgent backend (${API}). Check that the backend is running on port 8000. Original error: ${error.message}`));
    }
    throw error;
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(errorDetail(data.detail) || tx(`请求失败（HTTP ${response.status}）`, `Request failed (HTTP ${response.status})`));
  return data;
}

function renderInlineMarkdown(text, keyPrefix = "md") {
  const { source, formulas } = extractInlineMath(text);
  return renderInlineMarkdownText(source, keyPrefix, formulas);
}

function renderInlineMarkdownText(text, keyPrefix = "md", formulas = []) {
  const withMath = (value, key) => expandInlineMath(value, formulas, key);
  const normalized = String(text ?? "").replace(/\\([*_`])/g, "$1");
  // Underscore emphasis only at word boundaries, so identifiers like not_started stay literal.
  const tokenPattern = /(\*\*[^*]+\*\*|(?<![A-Za-z0-9])__[^_\s][^_]*__(?![A-Za-z0-9])|`[^`]+`|\*[^*\s][^*]*\*|(?<![A-Za-z0-9])_[^_\s][^_]*_(?![A-Za-z0-9])|\[[^\]]+\]\([^)]+\))/g;
  const parts = normalized.split(tokenPattern);
  return parts.map((part, index) => {
    if (!part) return null;
    if ((part.startsWith("**") && part.endsWith("**")) || (part.startsWith("__") && part.endsWith("__"))) return <strong key={`${keyPrefix}-${index}`}>{withMath(part.slice(2, -2), `${keyPrefix}-${index}`)}</strong>;
    if (part.startsWith("`") && part.endsWith("`")) return <code key={`${keyPrefix}-${index}`}>{part.slice(1, -1)}</code>;
    if ((part.startsWith("*") && part.endsWith("*")) || (part.startsWith("_") && part.endsWith("_"))) return <em key={`${keyPrefix}-${index}`}>{withMath(part.slice(1, -1), `${keyPrefix}-${index}`)}</em>;
    const link = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
    if (link) return <a key={`${keyPrefix}-${index}`} href={link[2]} target="_blank" rel="noreferrer">{withMath(link[1], `${keyPrefix}-${index}`)}</a>;
    return withMath(part, `${keyPrefix}-${index}`);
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
  let table = [];
  let mathLines = [];
  let mathClose = null;
  const splitRow = (row) => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
  const flushTable = () => {
    if (!table.length) return;
    const rows = table.filter((row) => !/^\s*\|?\s*:?-{2,}/.test(row)).map(splitRow);
    const [head, ...body] = rows;
    blocks.push(<div className="md-table-wrap" key={`tbl-${blocks.length}`}><table className="md-table"><thead><tr>{head.map((cell, i) => <th key={i}>{renderInlineMarkdown(cell, `th-${blocks.length}-${i}`)}</th>)}</tr></thead><tbody>{body.map((row, r) => <tr key={r}>{row.map((cell, i) => <td key={i}>{renderInlineMarkdown(cell, `td-${blocks.length}-${r}-${i}`)}</td>)}</tr>)}</tbody></table></div>);
    table = [];
  };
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
    if (mathClose) {
      const end = line.indexOf(mathClose);
      if (end < 0) { mathLines.push(line); return; }
      mathLines.push(line.slice(0, end));
      blocks.push(renderTex(mathLines.join("\n"), true, `math-${blocks.length}`, true));
      mathLines = []; mathClose = null;
      return;
    }
    const mathOpen = mathBlockOpener(line);
    if (mathOpen) {
      const end = mathOpen.rest.indexOf(mathOpen.close);
      if (end < 0) { flushParagraph(); flushList(); flushTable(); mathClose = mathOpen.close; mathLines = [mathOpen.rest]; return; }
      if (!mathOpen.rest.slice(end + mathOpen.close.length).trim()) {
        flushParagraph(); flushList(); flushTable();
        blocks.push(renderTex(mathOpen.rest.slice(0, end), true, `math-${blocks.length}`, true));
        return;
      }
    }
    if (/^\s*\|.*\|\s*$/.test(line)) { flushParagraph(); flushList(); table.push(line); return; }
    flushTable();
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
  flushParagraph(); flushList(); flushTable();
  if (inCode) blocks.push(<pre key="code-open"><code>{code.join("\n")}</code></pre>);
  if (mathClose) blocks.push(<p key="math-open">{mathLines.join(" ")}</p>);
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
        throw new Error(tx("后台任务执行失败。请查看后端日志或重新发送消息。", "The background job failed. Check the backend log or send the message again."));
      }
    } else if (response.status !== 404) {
      throw new Error(tx(`无法恢复消息状态（HTTP ${response.status}）。`, `Could not recover the message status (HTTP ${response.status}).`));
    }
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  throw new Error(tx("流式连接中断，后台任务状态仍未确认。请刷新 Chat 查看是否已保存结果。", "The stream was interrupted and the job status is unknown. Refresh the chat to see whether the result was saved."));
}

async function consumeSSE(response, onDelta, recover) {
  if (!response.ok) {
    const errData = await response.json().catch(() => ({}));
    throw new Error(errData.detail || tx(`流式请求失败（HTTP ${response.status}）`, `Streaming request failed (HTTP ${response.status})`));
  }
  if (!response.body) throw new Error(tx("当前浏览器不支持流式响应。", "This browser does not support streaming responses."));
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
    else if (eventType === "error" || payload.type === "error") throw new Error(payload.message || tx("Main Agent 流式响应失败。", "The Main Agent streaming response failed."));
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
    throw new Error(tx("流式连接提前结束，已显示的部分内容保留。", "The stream ended early; the part already shown is kept."));
  }
  return result;
}

function formatActivity(action) {
  if (typeof action !== "string") return tx("已执行一项项目操作", "Ran a project action");
  if (action.startsWith("list_project_files:")) return tx("已检查项目目录", "Checked the project folder");
  if (action.startsWith("read_project_file:")) return tx("已读取项目文件", "Read a project file");
  if (action.startsWith("write_project_file:")) return tx("已写入项目文件", "Wrote a project file");
  if (action.startsWith("replace_project_text:")) return tx("已修改项目文件", "Edited a project file");
  return action;
}

function displayProposalValue(value) {
  if (value === null || value === undefined || value === "") return tx("未指定", "Not specified");
  if (Array.isArray(value)) return value.length ? value.map((item, index) => <li key={index}>{typeof item === "object" ? displayProposalValue(item) : String(item)}</li>) : <span>{tx("未指定", "Not specified")}</span>;
  if (typeof value === "object") {
    const entries = Object.entries(value);
    return entries.length ? <ul>{entries.map(([key, item]) => <li key={key}><strong>{key.replaceAll("_", " ")}: </strong>{typeof item === "object" ? displayProposalValue(item) : String(item)}</li>)}</ul> : <span>{tx("未指定", "Not specified")}</span>;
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
  const actionLabel = action?.type === "initiation.validate" ? tx("验证立项方案完整性", "Validate the initiation package") : action?.type === "initiation.approve" ? tx("确认完整方案并正式立项", "Approve the package and create the project") : tx("提交完整立项方案，进入一次性审批", "Submit the full package for approval");
  return (
    <section className="initiation-package-card" aria-label={tx("立项方案", "Project Initiation Package")}>
      <header className="initiation-package-header">
        <div><span className="proposal-confirmation-kicker">{packageData.status === "pending_approval" ? tx("待负责人审核", "PRODUCT OWNER REVIEW") : packageData.status === "ready_for_approval" ? tx("可以提交", "READY FOR SUBMISSION") : tx("立项方案草稿", "INITIATION PACKAGE DRAFT")}</span><h3>{tx("项目立项方案", "Project initiation package")}</h3></div>
        <span className={`initiation-package-status ${packageData.status === "pending_approval" ? "pending" : packageData.status === "ready_for_approval" ? "ready" : "draft"}`}>{enumText(packageData.status || "draft")}</span>
      </header>
      <h4>{packageData.title || packageData.summary || tx("立项方案", "Project Initiation Package")}</h4>
      <div className="proposal-confirmation-meta"><span>{tx("提案 ID：", "Proposal ID:")} {packageData.proposal_id}</span><span>{tx("方案版本：V", "Package: V")}{packageData.package_version || "—"}</span></div>
      {packageData.objective && <div className="initiation-package-summary">{packageData.objective}</div>}
      <div className="initiation-package-grid">
        {[ [tx("业务范围", "Business Scope"), scope.business], [tx("数据范围", "Data Scope"), scope.data], [tx("技术范围", "Technical Scope"), scope.technical] ].map(([label, value]) => (
          <div className="initiation-package-tile" key={label}><strong>{label}</strong><span>{value ? tx("已纳入立项包", "Included") : tx("缺少内容", "Missing")}</span></div>
        ))}
      </div>
      <div className="initiation-package-detail"><strong>{tx("业务范围", "Business Scope")}</strong><div>{displayProposalValue(scope.business)}</div></div>
      <div className="initiation-package-detail"><strong>{tx("数据范围", "Data Scope")}</strong><div>{displayProposalValue(scope.data)}</div></div>
      <div className="initiation-package-detail"><strong>{tx("技术范围", "Technical Scope")}</strong><div>{displayProposalValue(scope.technical)}</div></div>
      <div className="initiation-package-detail"><strong>{tx("就绪依据", "Readiness Evidence")}</strong><div>{displayProposalValue(readiness.items || [])}</div></div>
      <div className="initiation-package-detail"><strong>{tx("项目计划", "Project Plan")}</strong><div>{displayProposalValue(plan)}</div></div>
      <div className="initiation-package-detail"><strong>{tx("资源分析与建议团队", "Resource Analysis & Proposed Team")}</strong><div>{displayProposalValue({ resource_analysis: resources, team_plan: team })}</div></div>
      <div className="initiation-package-detail"><strong>{tx("交付物与风险", "Deliverables & Risks")}</strong><div>{displayProposalValue({ deliverables: packageData.deliverables || [], risks: packageData.risks || [] })}</div></div>
      <div className="initiation-package-metrics">
        <div><strong>{tx("就绪状态", "Readiness")}</strong><span>{enumText(readiness.status || "unknown")}</span></div>
        <div><strong>{tx("任务", "Tasks")}</strong><span>{listCount(plan.tasks)}</span></div>
        <div><strong>{tx("里程碑", "Milestones")}</strong><span>{listCount(plan.milestones)}</span></div>
        <div><strong>{tx("建议的 Agent", "Proposed Agents")}</strong><span>{listCount(team.members || resources.required_agents)}</span></div>
        <div><strong>{tx("交付物", "Deliverables")}</strong><span>{listCount(packageData.deliverables)}</span></div>
        <div><strong>{tx("风险", "Risks")}</strong><span>{listCount(packageData.risks)}</span></div>
      </div>
      {Array.isArray(readiness.blocking_items) && readiness.blocking_items.length > 0 && <div className="initiation-package-blockers"><strong>{tx("阻碍就绪的问题", "Readiness Blockers")}</strong><ul>{readiness.blocking_items.map((item, index) => <li key={index}>{typeof item === "string" ? item : JSON.stringify(item)}</li>)}</ul></div>}
      {packageData.validation?.valid === false && Array.isArray(packageData.validation.errors) && <div className="initiation-package-blockers"><strong>{tx("后端校验问题", "Backend Validation Issues")}</strong><ul>{packageData.validation.errors.map((item, index) => <li key={index}>{item}</li>)}</ul></div>}
      {Array.isArray(packageData.acceptance_criteria) && packageData.acceptance_criteria.length > 0 && <div className="initiation-package-detail"><strong>{tx("验收标准", "Acceptance criteria")}</strong><ul>{packageData.acceptance_criteria.map((item, index) => <li key={index}>{typeof item === "string" ? item : JSON.stringify(item)}</li>)}</ul></div>}
      <footer className="proposal-confirmation-footer">
        <p>{action?.type === "initiation.approve" ? tx("这是完整立项方案的一次性审批。批准后创建正式 Project 和不可变 Baseline；不会自动授权开始执行。", "This is the one-time approval of the full package. Approving creates the Project and a fixed Baseline; it does not start execution.") : packageData.status === "pending_approval" ? tx("完整立项方案已提交，等待 Product Owner 对当前版本作出一次性决策。", "The package has been submitted and is waiting for the Product Owner to decide on this version.") : packageData.status === "ready_for_approval" ? tx("后端已验证该版本。仍需提交审批并由 Product Owner 作出决定；此状态不代表已批准。", "The backend has validated this version. It still has to be submitted and decided by the Product Owner; this is not an approval.") : packageData.status === "changes_requested" ? tx("该版本已被要求修改。请在聊天框告诉 Main Agent 需要调整的内容，Main Agent 会保留旧版本并生成新的 Package Version。", "Changes were requested for this version. Tell the Main Agent in the chat what to change; it keeps the old version and creates a new Package Version.") : tx("这是立项方案草稿。草稿保存不代表 Readiness 已通过；需要完成后端验证后才能提交审批。", "This is a draft package. Saving a draft does not mean Readiness has passed; it must be validated by the backend before it can be submitted.")}</p>
        {action && <div className="proposal-confirmation-actions">
          {action.type === "initiation.approve" && <button type="button" disabled={busy} className="chat-action-button" onClick={() => onAction({ ...action, type: "initiation.request_changes" })}>{tx("要求修改", "Request changes")}</button>}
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
    <section className="proposal-confirmation-card" aria-label={tx("提案确认内容", "Proposal confirmation content")}>
      <header className="proposal-confirmation-header">
        <div><span className="proposal-confirmation-kicker">{tx("提案草稿审核", "PROPOSAL DRAFT REVIEW")}</span><h3>{tx("项目提案草稿", "Project proposal draft")}</h3></div>
        <span className="proposal-confirmation-status">{enumText(confirmation.status || "draft")}</span>
      </header>
      <h4>{confirmation.title || tx("未命名提案", "Untitled Proposal")}</h4>
      <div className="proposal-confirmation-meta"><span>{tx("提案 ID：", "Proposal ID:")} {confirmation.proposal_id}</span><span>{tx("内容快照：", "Snapshot: ")}{formatLocalTime(confirmation.updated_at)}</span></div>
      <div className="proposal-confirmation-section"><strong>{tx("1. 项目目标", "1. Objective")}</strong><div>{displayProposalValue(confirmation.objective)}</div></div>
      <div className="proposal-confirmation-section"><strong>{tx("2. 项目范围", "2. Scope")}</strong><div>{displayProposalValue(confirmation.scope)}</div></div>
      <div className="proposal-confirmation-section"><strong>{tx("3. 交付成果", "3. Deliverables")}</strong><div>{displayProposalValue(confirmation.deliverables)}</div></div>
      <div className="proposal-confirmation-section"><strong>{tx("4. 里程碑", "4. Milestones")}</strong><div>{displayProposalValue(confirmation.milestones)}</div></div>
      <div className="proposal-confirmation-section"><strong>{tx("5. 时间计划", "5. Timeline")}</strong><div>{displayProposalValue(confirmation.timeline)}</div></div>
      <div className="proposal-confirmation-section"><strong>{tx("6. 风险", "6. Risks")}</strong><div>{displayProposalValue(confirmation.risks)}</div></div>
      <div className="proposal-confirmation-section"><strong>{tx("7. 假设与约束", "7. Assumptions and constraints")}</strong><div>{displayProposalValue(confirmation.assumptions)}</div></div>
      <footer className="proposal-confirmation-footer">
        <p>{tx("这是立项准备阶段的 Proposal 草稿，不是正式立项审批。请继续在聊天框中完善 Scope、Readiness、Plan 和 Team/Resources，最终统一提交一个完整立项方案。", "This is a proposal draft from the preparation stage, not the formal approval. Keep refining Scope, Readiness, Plan and Team/Resources in the chat, then submit one complete initiation package.")}</p>
        <div className="proposal-confirmation-actions">
          {teamAction && <button type="button" disabled={busy} className="chat-action-button" onClick={() => onAction(teamAction)}>{tx("开始规划团队", "Start Team Planning")}</button>}
          {approveAction && <button type="button" disabled={busy} className="chat-action-button primary" onClick={() => onAction(approveAction)}>{tx("确认以上提案并正式立项", "Approve this proposal and create the project")}</button>}
        </div>
      </footer>
    </section>
  );
}

// V2.22.10.0: every deliverable of a Project in one ZIP.
function downloadProjectZip(projectId) {
  window.open(`${API}/v1/projects/${projectId}/artifacts.zip`, "_blank", "noopener");
}

// Reveal a Project's deliverables folder (or whole workspace) in Finder/Explorer.
async function openProjectFolder(action, setError) {
  try {
    const result = await request(`/v1/projects/${action.project_id}/open-folder`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target: action.target || "artifacts" })
    });
    if (!result.opened) setError(tx(`无法自动打开文件夹，请手动打开：${result.path}`, `Could not open the folder automatically. Open it yourself: ${result.path}`));
  } catch (err) {
    setError(tx(`无法打开文件夹：${err.message}`, `Could not open the folder: ${err.message}`));
  }
}

// Stop a running Project from a button (no model round-trip). Continue undoes it.
async function stopProjectFromChat(action, setError) {
  if (!window.confirm(tx("停止执行这个项目？正在进行的任务会被中断并放回「未开始」，已完成的工作都保留。之后点「继续执行」可以接着做。", "Stop this project's execution? The running task is interrupted and put back to not started; finished work is kept. \"Continue execution\" picks it up later."))) return false;
  try {
    await request(`/v1/projects/${action.project_id}/stop`, { method: "POST" });
    return true;
  } catch (err) {
    setError(tx(`无法停止：${err.message}`, `Could not stop: ${err.message}`));
    return false;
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
    setError(tx(`无法继续执行：${err.message}`, `Could not resume: ${err.message}`));
  }
}

// Install approved Python libraries from a chat button, then report the result.
async function installPackagesFromChat(action, setNotice, setError) {
  try {
    const started = await request("/python-packages/install", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ packages: action.packages || [] }) });
    let job = started.job;
    setNotice(tx(`正在安装 ${job.packages.join("、")}，通常需要一两分钟…`, `Installing ${job.packages.join(", ")}; this usually takes a minute or two…`));
    for (let i = 0; i < 450 && job.status === "running"; i += 1) {
      await new Promise(resolve => setTimeout(resolve, 2000));
      job = (await request(`/python-packages/jobs/${job.job_id}`)).job;
    }
    if (job.status === "succeeded") setNotice(tx(`安装完成：${Object.entries(job.installed).map(([name, version]) => `${name} ${version}`).join("、")}。可以让 Agent 继续了。`, `Installed: ${Object.entries(job.installed).map(([name, version]) => `${name} ${version}`).join(", ")}. The Agent can continue now.`));
    else setError(tx("安装没有成功。在 Tool 页面 → Python → 库 里可以看到日志。", "The install did not succeed. The log is on the Tool page under Python → Libraries."));
  } catch (err) { setError(err.message); }
}

async function decideQaDisputeFromChat(action, chatId, setError) {
  // The backend records the decision, posts a notice in the chat and resumes execution.
  try {
    await request(`/v1/projects/${action.project_id}/tasks/${action.task_id}/qa-dispute`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ choice: action.choice, conversation_id: chatId || null })
    });
  } catch (err) {
    setError(err.message);
  }
}

async function savePlaybookFromChat(action, setError) {
  // The backend writes the confirmation into the chat and removes the button;
  // callers refresh the chat afterwards to show it.
  try {
    await request(`/v1/projects/${action.project_id}/playbook`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({})
    });
    return true;
  } catch (err) {
    setError(tx(`无法保存 Playbook：${err.message}`, `Could not save the Playbook: ${err.message}`));
    return false;
  }
}

function RequirementEditor({ items, onChange, onSave, onCancel, busy }) {
  // V2.22.7.1: while the checklist is edited, the card's own buttons are hidden, so "Cancel editing"
  // is the only cancel on screen; Esc discards the edit too.
  const update = (index, value) => onChange(items.map((item, i) => (i === index ? value : item)));
  return <div className="requirement-editor" role="group" aria-label={tx("编辑需求清单", "Edit checklist")}
    onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); onCancel(); } }}>
    <div className="requirement-editor-title">{tx("编辑需求清单（保存后更新上面的草稿；取消编辑不会影响草稿）", "Edit checklist (saving updates the draft above; cancelling the edit leaves it unchanged)")}</div>
    {items.map((item, index) => <div className="requirement-editor-row" key={index}>
      <b>R{index + 1}</b>
      <input value={item} onChange={event => update(index, event.target.value)} />
      <button className="icon-button" title={tx("删除这一条", "Remove this item")} onClick={() => onChange(items.filter((_, i) => i !== index))}>×</button>
    </div>)}
    <div className="prompt-actions">
      <button className="quiet-button" onClick={() => onChange([...items, ""])}>{tx("添加一条", "Add item")}</button>
      <button className="chat-action-button primary" disabled={busy || !items.some(item => item.trim())} onClick={onSave}>{tx("保存清单", "Save checklist")}</button>
      <button className="chat-action-button" onClick={onCancel}>{tx("取消编辑", "Cancel editing")}</button>
    </div>
  </div>;
}

function App() {
  const [activeSection, setActiveSection] = useState("chat");
  const [requirementEdit, setRequirementEdit] = useState(null);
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
  // Bumped when the display time zone is known, so times re-render in it.
  const [, setTimeZoneRevision] = useState(0);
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
      setError(tx(`压缩失败：${err.message}`, `Compaction failed: ${err.message}`));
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
        setModelsError(tx("Ollama 可以连接，但没有返回已安装的模型。请运行 `ollama list` 检查 Ollama 服务。", "Ollama is reachable, but it returned no installed models. Run `ollama list` and check the Ollama service."));
      } else {
        setModelsError("");
      }
    } catch (err) {
      setModels([]);
      setModelsError(tx(`无法加载已安装的 Ollama 模型：${err.message}。请确认 Ollama 正在运行，并且 OLLAMA_BASE_URL 指向正确的本地服务。`, `Could not load installed Ollama models: ${err.message}. Check that Ollama is running and OLLAMA_BASE_URL points to the correct local service.`));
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
    // "Follow system" language: the browser language follows the computer's language.
    // Background project work has no browser request, so the backend stores it.
    const systemLanguage = navigator.languages?.[0] || navigator.language;
    let systemTimeZone = "";
    try { systemTimeZone = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch { /* very old browser */ }
    request("/ui-settings", { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ system_language: systemLanguage || null, system_timezone: systemTimeZone || null }) })
      .then(settings => { setDisplayTimeZone(settings.effective_timezone); setUiLanguage(settings.effective_language); setTimeZoneRevision(value => value + 1); })
      .catch(() => {});
    // A language change in Settings re-renders every page in the new language.
    const onLanguage = () => setTimeZoneRevision(value => value + 1);
    window.addEventListener("localagent:ui-language", onLanguage);
    return () => window.removeEventListener("localagent:ui-language", onLanguage);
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
  const lastContextReport = useContextSnapshot(activeChat);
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
      setNotice(tx("项目权限已更新", "Project access updated"));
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
        if ((updated.project_id || null) !== (projectId || null)) throw new Error(tx("服务器没有保存所选的项目关联。", "Server did not persist the selected Project binding."));
        await refreshChats(targetChat.id);
        setActiveChatId(targetChat.id);
      }
      if (projectId) {
        setCategoryFilter("Project");
        setNotice(tx(`当前 Chat 已绑定项目：${chatProjects.find(project => project.id === projectId)?.name || "Project"}`, `This chat is now linked to project: ${chatProjects.find(project => project.id === projectId)?.name || "Project"}`));
      } else {
        setNotice(tx("当前 Chat 已解除项目绑定", "This chat is no longer linked to a project"));
      }
      setError("");
    } catch (err) { setError(tx(`无法切换当前 Project：${err.message}`, `Could not switch the project: ${err.message}`)); }
  }

  async function createCategory() {
    const name = window.prompt(tx("新分类名称：", "New category name:"));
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
    const name = window.prompt(tx("修改分类名称：", "Rename category:"), oldName);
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
    const confirmed = window.confirm(tx(`永久删除分类“${category}”？\n\n该操作无法撤销。分类下的 ${count} 条对话会保留，并移动到“未分类”。`, `Delete the category "${category}" permanently?\n\nThis cannot be undone. Its ${count} chats are kept and moved to "Uncategorised".`));
    if (!confirmed) return;
    try {
      const result = await request(`/categories/${encodeURIComponent(category)}`, { method: "DELETE" });
      setCategories(result.categories || []);
      if (categoryFilter === category) setCategoryFilter("全部对话");
      await refreshChats(activeChatId);
      setNotice(tx("分类已删除，对话已保留", "Category deleted; its chats were kept"));
    } catch (err) { setError(err.message); }
  }

  async function deleteChat(chat) {
    const confirmed = window.confirm(tx(`永久删除对话“${chat.title}”？\n\n该对话及其全部消息将被永久删除，无法恢复。`, `Delete the chat "${chat.title}" permanently?\n\nThe chat and all its messages will be deleted and cannot be recovered.`));
    if (!confirmed) return;
    try {
      await request(`/chats/${chat.id}`, { method: "DELETE" });
      const remaining = chats.filter((item) => item.id !== chat.id);
      setChats(remaining);
      if (activeChatId === chat.id) {
        const nextVisible = remaining.find((item) => categoryFilter === "全部对话" || item.category === categoryFilter);
        setActiveChatId(nextVisible?.id || remaining[0]?.id || null);
      }
      setNotice(tx("对话及其消息已永久删除", "Chat and its messages deleted"));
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
    const title = window.prompt(tx("修改对话名称：", "Rename chat:"), chat.title);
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
      setError(tx("请通过 Move to Project 选择一个正式项目。", "Use Move to Project to pick a project."));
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
      setNotice(tx(`Chat 已关联到项目：${chatProjects.find(project => project.id === projectId)?.name || "Project"}`, `Chat linked to project: ${chatProjects.find(project => project.id === projectId)?.name || "Project"}`));
    } catch (err) { setError(tx(`无法关联 Project：${err.message}`, `Could not link the project: ${err.message}`)); }
  }

  async function removeChatFromProject(chat) {
    try {
      await request(`/chats/${chat.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category: "Temp", project_id: null }),
      });
      await refreshChats(chat.id);
      setNotice(tx("Chat 已从 Project 解除关联，并移回 Temp。", "Chat unlinked from the project and moved back to Temp."));
    } catch (err) { setError(tx(`无法解除 Project 关联：${err.message}`, `Could not unlink the project: ${err.message}`)); }
  }

  async function sendMessage(event, overrideText = null) {
    event?.preventDefault();
    // overrideText: a card button (e.g. quick project Confirm) sends its fixed
    // message through the same streaming turn, leaving the composer untouched.
    const isOverride = typeof overrideText === "string" && overrideText.trim().length > 0;
    if ((!isOverride && !message.trim() && !contextFiles.length) || busy) return;
    const content = isOverride ? overrideText.trim() : (message.trim() || tx("请分析附件", "Please analyse the attachments"));
    const submittedContextFiles = isOverride ? [] : [...contextFiles];
    if (!isOverride) {
      setMessage("");
      setContextFiles([]);
    }
    setBusy(true);
    setError("");
    setNotice((content.startsWith("/搜索") || content.startsWith("/search")) ? tx("正在搜索相关资料…", "Searching…") : tx("Main Agent 正在处理…", "Main Agent is working…"));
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
        item._local_id === assistantLocalId ? { ...item, streaming: false, failed: true, content: streamedText || tx("响应中断，尚未收到完整回复。", "The response was interrupted before it was complete.") } : item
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
    if (action.type === "project.download_zip") { downloadProjectZip(action.project_id); return; }
    if (action.type === "project.resume") { await resumeProjectFromChat(action, activeChatId, setError); await refreshChats(activeChatId); return; }
    if (action.type === "project.stop") { if (await stopProjectFromChat(action, setError)) await refreshChats(activeChatId); return; }
    if (action.type === "project.qa_dispute") { await decideQaDisputeFromChat(action, activeChatId, setError); await refreshChats(activeChatId); return; }
    if (action.type === "project.save_playbook") { await savePlaybookFromChat(action, setError); await refreshChats(activeChatId); return; }
    if (action.type === "python.install_packages") { await installPackagesFromChat(action, setNotice, setError); return; }
    if (!activeChatId || busy) return;
    if (action.type === "quick_project.edit_requirements") {
      setRequirementEdit({ items: [...(action.requirements || [])], prefix: action.message_prefix || tx("需求清单：", "Requirements:") });
      return;
    }
    if (action.type?.startsWith("quick_project.")) {
      // A destructive card action asks first (V2.22.7.1).
      if (action.confirm_text && !window.confirm(action.confirm_text)) return;
      setRequirementEdit(null);
      await sendMessage(null, action.message);
      return;
    }
    if (action.type === "initiation.request_changes") {
      const comment = window.prompt(tx("请说明需要修改的内容：", "What should be changed?"));
      if (comment === null || !comment.trim()) return;
      action = { ...action, comment: comment.trim() };
    }
    if (action.type === "proposal.formal_approve" || action.type === "initiation.approve") {
      const confirmed = window.confirm(action.type === "initiation.approve"
        ? tx(`确认批准完整 Project Initiation Package 并创建正式 Project？\n\nProposal ID: ${action.proposal_id}\n\n批准后将建立 Scope、Plan 和 Team Plan Baseline，但不会自动授权执行。`, `Approve the full Project Initiation Package and create the Project?\n\nProposal ID: ${action.proposal_id}\n\nApproving sets the Scope, Plan and Team Plan Baseline; it does not authorise execution.`)
        : tx(`确认正式批准以下提案并创建 Project？\n\n${action.proposal_title || action.proposal_id}\nProposal ID: ${action.proposal_id}\n\n本次批准仅针对卡片展示的内容快照。Execution 不会因此获得授权。`, `Approve this proposal and create the Project?\n\n${action.proposal_title || action.proposal_id}\nProposal ID: ${action.proposal_id}\n\nThe approval covers only the snapshot shown on the card. It does not authorise execution.`));
      if (!confirmed) return;
    }
    setBusy(true);
    setError("");
    setNotice(tx("正在执行操作…", "Working…"));
    try {
      const data = await request(`/chats/${activeChatId}/actions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: action.type, proposal_id: action.proposal_id, snapshot_hash: action.snapshot_hash || null, comment: action.comment || "" }),
      });
      setChats((current) => current.map((chat) => chat.id === data.chat.id ? data.chat : chat));
      if (data.chat.project_id) setNotice(tx(`Project 已创建：${data.chat.project_id}`, `Project created: ${data.chat.project_id}`));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
      window.setTimeout(() => setNotice(""), 2600);
    }
  }

  async function addFolder(parent = selectedFolder) {
    const name = window.prompt(tx("新文件夹名称：", "New folder name:"));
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
    setNotice(tx(`正在接收 ${chosen.length} 个附件…`, `Receiving ${chosen.length} attachment(s)…`));
    try {
      let targetChat = activeChat;
      if (!targetChat) {
        targetChat = await createChat(DEFAULT_CHAT_CATEGORY);
        if (!targetChat) throw new Error(tx("无法创建 Chat，附件未上传。", "Could not create a chat; the attachments were not uploaded."));
      }
      const uploaded = [];
      const failures = [];
      for (const file of chosen) {
        setNotice(tx(`正在上传：${file.name}`, `Uploading: ${file.name}`));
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
        const visual = eligible.filter(item => isVisualAttachment(item.name || item.path));
        setNotice(tx(`已收到 ${uploaded.length} 个附件并登记到全局资源库；${eligible.length} 个可加入本轮上下文${visual.length ? `（其中 ${visual.length} 个图片或 PDF 正在识别文字）` : ""}${unsupported.length ? `；${unsupported.length} 个已保存，但当前上下文不支持其格式` : ""}`, `Received ${uploaded.length} attachment(s) and added them to the resource library; ${eligible.length} can go into this turn's context${visual.length ? ` (recognising the text of ${visual.length} image(s) or PDF(s))` : ""}${unsupported.length ? `; ${unsupported.length} saved, but their format is not supported as context` : ""}`));
        await refreshFiles();
      }
      if (failures.length) setError(tx(`部分附件上传失败：${failures.join("；")}`, `Some attachments failed to upload: ${failures.join("; ")}`));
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
      setNotice(tx(`已接收 ${results.length} 个文件；${registered} 个资源已检查并登记${unsupported ? `；${unsupported} 个格式暂不支持数据检查` : ""}${failed ? `；${failed} 个检查/登记失败` : ""}`, `Received ${results.length} file(s); ${registered} checked and registered${unsupported ? `; ${unsupported} in a format that cannot be checked yet` : ""}${failed ? `; ${failed} failed to check or register` : ""}`));
      await refreshFiles();
      window.setTimeout(() => setNotice(""), 2200);
    } catch (err) { setError(err.message); }
  }

  async function moveItem(source, destination) {
    if (source === destination || destination.startsWith(`${source}/`)) return;
    const itemName = source.split("/").pop();
    if (!window.confirm(tx(`将“${itemName}”移动到“${destination || "工作区根目录"}”？`, `Move "${itemName}" to "${destination || "workspace root"}"?`))) return;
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
    const destination = window.prompt(tx("复制到工作区文件夹（用 . 表示工作区根目录）：", "Copy to workspace folder (use . for the workspace root):"), selectedFolder || ".");
    if (destination === null) return;
    try {
      await request("/files/copy", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ source: entry.path, destination_folder: destination.trim() || "." }) });
      await refreshFiles();
      setNotice(tx(`已复制 ${entry.name}。`, `Copied ${entry.name}.`));
    } catch (err) { setError(err.message); }
  }

  async function deleteFile(entry) {
    if (!window.confirm(tx(`永久删除 ${entry.path}？此操作无法撤销。`, `Permanently delete ${entry.path}? This cannot be undone.`))) return;
    try {
      await request(`/files?path=${encodeURIComponent(entry.path)}`, { method: "DELETE" });
      setContextFiles((selected) => selected.filter((path) => path !== entry.path && !path.startsWith(`${entry.path}/`)));
      await refreshFiles();
      setNotice(tx(`已删除 ${entry.name}。`, `Deleted ${entry.name}.`));
    } catch (err) { setError(err.message); }
  }

  async function renameFile(entry) {
    const name = window.prompt(tx("修改名称：", "Rename:"), entry.name);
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
      const shown = workspaceEntryDisplay(entry, parent);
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
            <span className="file-name" title={shown.title}>{shown.label}{shown.meta && <small className="file-meta">{shown.meta}</small>}{shown.tag && <em className="file-tag">{shown.tag}</em>}</span>
            {!shown.fixed && <button className="row-action" title={tx(`重命名 ${entry.name}`, `Rename ${entry.name}`)} onClick={(event) => { event.stopPropagation(); renameFile(entry); }}>✎</button>}
            <button className="row-action" title={tx(`复制 ${entry.name}`, `Copy ${entry.name}`)} onClick={(event) => { event.stopPropagation(); copyFile(entry); }}>⧉</button>
            {!shown.fixed && <button className="row-action danger-action" title={tx(`删除 ${entry.name}`, `Delete ${entry.name}`)} onClick={(event) => { event.stopPropagation(); deleteFile(entry); }}>×</button>}
            {!isFolder && <input aria-label={tx(`将 ${entry.name} 加入上下文`, `Add ${entry.name} to the context`)} type="checkbox" checked={contextFiles.includes(entry.path)} onClick={(e) => e.stopPropagation()} onChange={() => toggleContext(entry.path)} />}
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
          <button className={`primary-nav-item ${activeSection === "chat" ? "active" : ""}`} onClick={() => setActiveSection("chat")}><span>▤</span><b>{tx("对话", "Chat & Inquiry")}</b></button>
          <button className={`primary-nav-item ${activeSection === "dashboard" ? "active" : ""}`} onClick={() => setActiveSection("dashboard")}><span>▦</span><b>{tx("项目", "Projects")}</b></button>
          <button className={`primary-nav-item ${activeSection === "workspace" ? "active" : ""}`} onClick={() => setActiveSection("workspace")}><span>▰</span><b>{tx("工作区", "Workspace")}</b></button>
          <button className={`primary-nav-item ${activeSection === "agents" ? "active" : ""}`} onClick={() => setActiveSection("agents")}><span>◈</span><b>{tx("Agent", "Agents")}</b></button>
          <button className={`primary-nav-item ${activeSection === "tools" ? "active" : ""}`} onClick={() => setActiveSection("tools")}><span>⌘</span><b>{tx("工具", "Tools")}</b></button>
          <button className={`primary-nav-item ${activeSection === "prompts" ? "active" : ""}`} onClick={() => setActiveSection("prompts")}><span>✎</span><b>{tx("提示词", "Prompts")}</b></button>
        </div>
        <div className="primary-nav-bottom"><button className={`primary-nav-item ${activeSection === "settings" ? "active" : ""}`} onClick={() => setActiveSection("settings")}><span>⚙</span><b>{tx("设置", "Settings")}</b></button><div className="primary-local" title={tx("Local Agent 版本", "Local Agent version")}><i/> {appVersion ? `v${appVersion}` : "Local Agent"}</div></div>
      </nav>
      {activeSection === "chat" && <aside className="sidebar">
        <div className="brand"><div className="brand-mark">LA</div><div><strong>Local Agent</strong><small>{tx("对话工作台", "Chat workspace")}</small></div><span className="local-dot" title={tx("本机运行", "Running locally")} /></div>

        <section className="side-section conversation-section chat-hierarchy">
          <div className="section-heading"><span>{tx("对话分类", "Chat categories")}</span><details className="chat-create-menu"><summary title={tx("新建", "New")}>＋</summary><div className="chat-create-popover"><button onClick={() => createChat(categoryFilter === "全部对话" || categoryFilter === "Project" ? DEFAULT_CHAT_CATEGORY : categoryFilter)}>{tx("新建 Chat", "New chat")}</button><button onClick={createCategory}>{tx("新建分类", "New category")}</button></div></details></div>
          {knownCategories.map((category, index) => {
            const categoryChats = category === "Project"
              ? chats.filter(chat => Boolean(chat.project_id))
              : chats.filter(chat => !chat.project_id && (chat.category || "未分类") === category);
            const projectGroups = category === "Project"
              ? Object.values(categoryChats.reduce((groups, chat) => {
                  const key = chat.project_id;
                  if (!key) return groups;
                  const project = chatProjects.find(item => item.id === key);
                  if (!groups[key]) groups[key] = { id: key, name: project?.name || chat.project_name || tx("未命名项目", "Unnamed Project"), chats: [] };
                  groups[key].chats.push(chat);
                  return groups;
                }, {}))
              : [];
            const independentChats = category === "Project" ? [] : categoryChats;
            if (!categoryChats.length && !DEFAULT_CATEGORIES.includes(category) && categoryFilter !== category) return null;
            // Collapsed by default; only the branch holding the open chat starts expanded.
            const expanded = expandedChatCategories[category] ?? categoryChats.some(chat => chat.id === activeChatId);
            return <div key={category} className={`category-tree-node ${categoryFilter === category ? "category-selected" : ""}`}>
              <div className="category-row">
                <button className={`category-item ${categoryFilter === category ? "active" : ""}`} onClick={() => { setCategoryFilter(category); setExpandedChatCategories(current => ({ ...current, [category]: !expanded })); }} aria-expanded={expanded}>
                  <span className={`category-dot dot-${index % 4}`} />{categoryText(category)}<em>{categoryChats.length}</em>
                </button>
                {!['Project', "未分类", "Uncategorised"].includes(category) && <details className="category-actions-menu" onClick={event => event.stopPropagation()}>
                  <summary title={tx(`分类操作：${category}`, `Category actions: ${category}`)} onKeyDown={event => event.stopPropagation()}>···</summary>
                  <div className="category-actions-popover">
                    <button onClick={() => renameCategory(category)}>{tx("重命名", "Rename")}</button>
                    <button className="danger" onClick={() => deleteCategory(category)}>{tx("删除分类", "Delete category")}</button>
                  </div>
                </details>}
              </div>
              {expanded && <div className="category-tree-children">
                {projectGroups.map(project => {
                  const projectExpanded = expandedChatProjects[project.id] ?? project.chats.some(chat => chat.id === activeChatId);
                  return <div className="project-tree-node" key={project.id}>
                    <button className="project-tree-label" aria-expanded={projectExpanded} onClick={() => { setCategoryFilter("Project"); setExpandedChatProjects(current => ({ ...current, [project.id]: !projectExpanded })); }}>
                      <span className="project-tree-caret">{projectExpanded ? "⌄" : "›"}</span><span className="project-tree-icon">▰</span><span className="project-tree-name">{project.name}</span><em>{project.chats.length}</em>
                    </button>
                    {projectExpanded && <div className="project-tree-chats">
                      {project.chats.map(chat => <div key={chat.id} role="button" tabIndex={0} className={`chat-entry tree-chat-entry ${chat.id === activeChatId ? "selected" : ""}`} onClick={() => setActiveChatId(chat.id)} onKeyDown={event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setActiveChatId(chat.id); } }} title={chat.title}>
                        <span className="chat-bullet">•</span><span className="chat-title">{chat.is_pinned ? "◆ " : ""}{chat.title}</span>
                        <details className="chat-more-menu" onClick={event => event.stopPropagation()}><summary title={tx("更多操作", "More actions")} onKeyDown={event => event.stopPropagation()}>···</summary><div className="chat-more-popover">
                          <button onClick={event => { event.stopPropagation(); toggleChatPin(chat); }}>{chat.is_pinned ? tx("取消置顶", "Unpin") : tx("置顶", "Pin")}</button>
                          <button onClick={event => { event.stopPropagation(); renameChat(chat); }}>{tx("重命名", "Rename")}</button>
                          <button onClick={event => { event.stopPropagation(); deleteChat(chat); }}>{tx("删除", "Delete")}</button>
                          <label className="chat-move-label">{tx("移到项目", "Move to Project")}<select value="" onChange={event => { event.stopPropagation(); moveChatToProject(chat, event.target.value); }}><option value="">{tx("选择项目…", "Select Project…")}</option>{chatProjects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select></label>
                          <button onClick={event => { event.stopPropagation(); removeChatFromProject(chat); }}>{tx("取消关联项目", "Unlink from Project")}</button>
                        </div></details>
                      </div>)}
                    </div>}
                  </div>;
                })}
                {independentChats.map(chat => <div key={chat.id} role="button" tabIndex={0} className={`chat-entry tree-chat-entry ${chat.id === activeChatId ? "selected" : ""}`} onClick={() => setActiveChatId(chat.id)} onKeyDown={event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setActiveChatId(chat.id); } }} title={chat.title}>
                  <span className="chat-bullet">•</span><span className="chat-title">{chat.is_pinned ? "◆ " : ""}{chat.title}</span>
                  <details className="chat-more-menu" onClick={event => event.stopPropagation()}><summary title={tx("更多操作", "More actions")} onKeyDown={event => event.stopPropagation()}>···</summary><div className="chat-more-popover">
                    <button onClick={event => { event.stopPropagation(); toggleChatPin(chat); }}>{chat.is_pinned ? tx("取消置顶", "Unpin") : tx("置顶", "Pin")}</button>
                    <button onClick={event => { event.stopPropagation(); renameChat(chat); }}>{tx("重命名", "Rename")}</button>
                    <button onClick={event => { event.stopPropagation(); deleteChat(chat); }}>{tx("删除", "Delete")}</button>
                    <label className="chat-move-label">{tx("移到分类", "Move to category")}<select value={chat.category || "未分类"} onChange={event => { event.stopPropagation(); chooseCategory(chat, event.target.value); }}>{knownCategories.filter(item => item !== "Project").map(item => <option key={item} value={item}>{item === "未分类" ? tx("未分类", "Uncategorised") : item}</option>)}</select></label>
                    <label className="chat-move-label">{tx("移到项目", "Move to Project")}<select value="" onChange={event => { event.stopPropagation(); moveChatToProject(chat, event.target.value); }}><option value="">{tx("选择项目…", "Select Project…")}</option>{chatProjects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select></label>
                  </div></details>
                </div>)}
                {!categoryChats.length && <div className="empty-small">{tx("这里还没有对话", "No chats here yet")}</div>}
              </div>}
            </div>;
          })}
        </section>

      </aside>}

      <main className="main-panel">
        <header className="topbar"><div className="breadcrumbs"><span>Local Agent</span><b>/</b>{activeSection === "dashboard" && projectBreadcrumb ? <><button className="breadcrumb-link" onClick={() => { setProjectBreadcrumb(null); setProjectBackSignal(value => value + 1); }}>{tx("项目", "Projects")}</button><b>/</b><strong className="breadcrumb-current-project">{projectBreadcrumb.name}</strong></> : <strong>{activeSection === "dashboard" ? tx("项目", "Projects") : activeSection === "chat" ? (activeChat?.project_id ? tx(`项目 · ${activeChat.project_name || activeChat.project_id}`, `Project · ${activeChat.project_name || activeChat.project_id}`) : (categoryText(activeChat?.category) || tx("对话", "Chat & Inquiry"))) : activeSection === "workspace" ? tx("工作区", "Workspace") : activeSection === "agents" ? tx("Agent 管理", "Agent Management") : activeSection === "tools" ? tx("工具管理", "Tool Management") : activeSection === "prompts" ? tx("提示词管理", "Prompt Management") : tx("设置", "Settings")}</strong>}</div><div className="top-actions">{activeSection === "dashboard" && projectBreadcrumb?.status && <span className={`status-pill status-${projectBreadcrumb.status} topbar-project-status`}>{statusText(projectStatusLabel(projectBreadcrumb.status))}</span>}{activeSection === "chat" && <><button className="quiet-button" onClick={() => { setShowContext((show) => !show); }}>{tx("上下文", "Context")} {Number(currentRequestEstimate || 0).toLocaleString()} / {Number(contextBudgetDisplay || 0).toLocaleString()} <span className="context-count">{contextFiles.length + recentMessages.length}</span></button></>}</div></header>

        {activeSection === "dashboard" ? <Dashboard onChatsChanged={async (chatId) => { await refreshChats(chatId); setCategoryFilter("Project"); }} onProjectSelection={setProjectBreadcrumb} projectBackSignal={projectBackSignal} /> : activeSection === "workspace" ? <WorkspacePage files={files} workspace={workspace} renderTree={renderTree} onUpload={() => fileInputRef.current?.click()} onCreateFolder={() => addFolder("")} /> : activeSection === "agents" ? <AgentManagementPage models={models} modelsLoading={modelsLoading} modelsError={modelsError} onRefreshModels={refreshModels} /> : activeSection === "tools" ? <ToolManagementPage request={request} /> : activeSection === "prompts" ? <PromptsPage request={request} /> : activeSection === "settings" ? <SettingsPage models={models} modelsLoading={modelsLoading} modelsError={modelsError} onRefreshModels={refreshModels} projectSettings={projectSettings} projectPathDraft={projectPathDraft} setProjectPathDraft={setProjectPathDraft} updateProjectSettings={updateProjectSettings} searchReady={searchReady} /> : <>


        {showContext && <div className="context-panel">
          <div className="context-panel-head"><div><strong>{tx("上下文", "Context")}</strong><small>{tx("本次请求的上下文。压缩只更新摘要，不删除原始消息。", "Current request context. Compaction updates the summary without deleting original messages.")}</small></div><button className="icon-button" onClick={() => setShowContext(false)}>×</button></div>
          <div className="context-usage-block">
            <div className="context-usage-heading"><label>{tx("预计输入额度", "Estimated Input Budget")}</label><strong>{projectedContextTokens.toLocaleString()} / {contextBudgetDisplay.toLocaleString()} {tx("Token", "Tokens")}</strong></div>
            <div className="context-progress-track"><div className={`context-progress-fill ${projectedContextPercent >= 90 ? "is-warning" : ""}`} style={{ width: `${projectedContextPercent}%` }} /></div>
            <div className="context-progress-meta"><span>{tx("预计用量：", "Estimated usage:")} {projectedContextPercent}%</span><span>{tx("剩余：", "Remaining:")} {Math.max(0, contextBudgetDisplay - projectedContextTokens).toLocaleString()}</span></div>
            <div className="context-draft-estimate">{tx("草稿输入：约", "Draft input: ~")}{draftTokensEstimate.toLocaleString()} {tx("Token（估算）", "tokens (estimate)")}</div>
          </div>
          <div className="context-category-list">
            <div className="context-category-row"><span><i className="context-category-dot system-dot" />{tx("系统上下文", "System Context")}</span><strong>{lastContextReport?.context_categories?.system_context_tokens?.toLocaleString?.() ?? "—"} {tx("Token", "tokens")}</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot project-dot" />{tx("项目上下文", "Project Context")}</span><strong>{lastContextReport?.context_categories?.project_context_tokens?.toLocaleString?.() ?? "—"} {tx("Token", "tokens")}</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot dynamic-dot" />{tx("会话 / 任务上下文（P5）", "Session / Task Context (P5)")}</span><strong>{lastContextReport?.context_categories?.session_context_tokens?.toLocaleString?.() ?? "0"} {tx("Token", "tokens")}</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot dynamic-dot" />{tx("当前对话上下文", "Current Chat Context")}</span><strong>{lastContextReport?.context_categories?.current_chat_context_tokens?.toLocaleString?.() ?? lastContextReport?.context_categories?.dynamic_context_tokens?.toLocaleString?.() ?? "—"} {tx("Token", "tokens")}</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot retrieved-dot" />{tx("检索到的上下文（其他对话）", "Retrieved Context (other Chats)")}</span><strong>{lastContextReport?.context_categories?.retrieved_context_tokens?.toLocaleString?.() ?? "0"} {tx("Token", "tokens")}</strong></div>
          </div>
          <div className="context-grid">
            <div><label>{tx("对话消息", "Chat Messages")}</label><span>{activeChat?.messages?.length || 0}</span></div>
            <div><label>{tx("已发送消息", "Messages Sent")}</label><span>{lastContextReport?.messages_sent ?? "—"}</span></div>
            <div><label>{tx("对话摘要", "Chat Summary")}</label><span>{lastContextReport?.summary_included ? tx("已使用", "Used") : tx("未使用", "Not used")}</span></div>
            <div><label>{tx("跨对话记忆", "Cross-chat Memory")}</label><span>{lastContextReport?.cross_chat_context_included ? tx("已检索", "Retrieved") : tx("未检索", "Not retrieved")}</span></div>
            <div><label>{tx("预计输入 Token", "Estimated Input Tokens")}</label><span>{lastContextReport?.estimated_request_tokens?.toLocaleString?.() ?? "—"}</span></div>
            <div><label>{tx("实际输入 Token", "Actual Input Tokens")}</label><span>{lastContextReport?.actual_input_tokens?.toLocaleString?.() ?? tx("暂无", "Not available")}</span></div>
            <div><label>{tx("实际输出 Token", "Actual Output Tokens")}</label><span>{lastContextReport?.actual_output_tokens?.toLocaleString?.() ?? tx("暂无", "Not available")}</span></div>
            <div><label>{tx("应用额度", "Application Budget")}</label><span>{contextBudgetDisplay.toLocaleString()}</span></div>
            <div><label>{tx("附件", "Attached Files")}</label><span>{contextFiles.length}</span></div>
          </div>
          {contextFiles.length > 0 && <div className="context-file-list">{contextFiles.map((path) => <span key={path}>▤ {path}</span>)}</div>}
          <div className="context-compact-row"><div><strong>{tx("压缩到最小", "Compact to Minimum")}</strong><small>{tx("把较早的消息总结成摘要，原始对话记录保持不变。", "Summarize older messages and keep the original chat history intact.")}</small></div><button className="primary-button compact-action" disabled={compacting || !activeChat?.messages?.length} onClick={compactActiveChat}>{compacting ? tx("正在压缩…", "Compacting…") : tx("压缩到最小", "Compact to Minimum")}</button></div>
          {compactionResult && <div className="context-compact-result"><strong>{compactionResult.status === "already_minimized" ? tx("上下文已经是最小", "Context is already at minimum") : compactionResult.status === "no_savings" ? tx("无法再减少 Token", "No further token reduction") : tx(`压缩完成 · 摘要 V${compactionResult.summary_version}`, `Compaction complete · Summary V${compactionResult.summary_version}`)}</strong><span>{Number(compactionResult.tokens_before).toLocaleString()} → {Number(compactionResult.tokens_after).toLocaleString()} {tx("预计 Token", "estimated tokens")}</span><span>{compactionResult.status === "already_minimized" ? tx("没有更多可以压缩的消息。", "No additional messages can be compacted.") : compactionResult.status === "no_savings" ? tx("新摘要没有更短，已保留之前的摘要。", "The previous summary was retained because the new summary was not shorter.") : tx(`节省 ${Number(compactionResult.tokens_saved).toLocaleString()} 个 Token · 保留 ${compactionResult.preserved_message_count} 条原始消息。`, `Saved ${Number(compactionResult.tokens_saved).toLocaleString()} tokens · ${compactionResult.preserved_message_count} original messages preserved.`)}</span></div>}
        </div>}

        <div className="conversation-area" ref={conversationAreaRef} onScroll={(event) => { const el = event.currentTarget; setShowScrollBottom(el.scrollHeight - el.scrollTop - el.clientHeight > 180); }}>
          {activeChat?.messages?.length ? (
            <div className="message-stack">
              {/* Quick project card buttons are live only on the latest assistant message. */}
              {activeChat.messages.filter((item) => item.role !== "tool" && !(item.role === "assistant" && item.tool_calls?.length)).map((item, index) => (
                item.origin === "system" ? (
                  <div key={`${item.created_at || index}-${index}`} className="message-row system-event">
                    <details className="system-event-card">
                      <summary>{tx("⚙ 执行遇到问题，系统已交给 Main Agent 处理（点开查看详情）", "⚙ Execution hit a problem and was handed to the Main Agent (click for details)")}</summary>
                      <div className="message-content"><MarkdownContent content={item.content} /></div>
                    </details>
                  </div>
                ) : (
                <div key={`${item.created_at || index}-${index}`} className={`message-row ${item.role}`}>
                  {item.role === "assistant" && <div className="assistant-avatar">LA</div>}
                  <div className={`message-bubble ${item.role}`}>
                    {item.role === "assistant" && <div className="message-author">Local Agent</div>}
                    <div className="message-content"><MarkdownContent content={item.content} /></div>
                    {item.context_files?.length > 0 && <div className="message-attachments">{item.context_files.map(path => <a key={path} href={`${API}/attachments/download?path=${encodeURIComponent(path)}`} target="_blank" rel="noreferrer" title={tx("打开或下载附件", "Open or download the attachment")}>▤ {path.split(/[\\\\/]/).pop()}</a>)}</div>}
                    {item.ui_confirmation?.kind === "initiation_package_confirmation" && <InitiationPackageCard confirmation={item.ui_confirmation} actions={item.ui_actions || []} busy={busy} onAction={executeChatAction}/>}
                    {item.ui_confirmation?.kind === "proposal_confirmation" && <ProposalConfirmationCard confirmation={item.ui_confirmation} actions={item.ui_actions || []} busy={busy} onAction={executeChatAction} />}
                    {!item.ui_confirmation && item.ui_actions?.length > 0 && !(item.ui_actions[0]?.type?.startsWith("quick_project.") && (item !== latestAssistantMessage || requirementEdit)) && <div className="chat-action-panel"><div className="chat-action-heading">{item.ui_actions[0]?.type?.startsWith("quick_project.") ? "" : tx("可执行操作", "Actions")}</div>{item.ui_actions.map((action, actionIndex) => <button key={`${action.type}-${actionIndex}`} className={`chat-action-button ${action.type === "proposal.formal_approve" || action.type === "quick_project.confirm" || action.type === "project.resume" || (action.type === "project.qa_dispute" && action.choice === "accept") || action.type === "python.install_packages" ? "primary" : action.type === "project.stop" ? "danger" : ""}`} disabled={busy && action.type !== "project.open_folder" && action.type !== "project.download_zip"} onClick={() => executeChatAction(action)}>{action.label}</button>)}</div>}
                    {requirementEdit && item === latestAssistantMessage && item.ui_actions?.some(action => action.type === "quick_project.edit_requirements") && <RequirementEditor items={requirementEdit.items} busy={busy}
                      onChange={items => setRequirementEdit({ ...requirementEdit, items })}
                      onCancel={() => setRequirementEdit(null)}
                      onSave={async () => { const lines = requirementEdit.items.map(text => text.trim()).filter(Boolean); const message = `${requirementEdit.prefix}\n${lines.map((text, index) => `R${index + 1}. ${text}`).join("\n")}`; setRequirementEdit(null); await sendMessage(null, message); }} />}
                    {item.pending && <div className="message-delivery-status">{tx("已发送 · 等待 Main Agent 回复", "Sent · waiting for the Main Agent")}</div>}
                    {item.failed && <div className="message-delivery-status failed">{tx("发送未完成，请检查连接后重试", "Not sent. Check the connection and try again")}</div>}
                    {item.actions?.length > 0 && <div className="tool-activity"><strong>{tx("执行记录", "Activity")}</strong>{item.actions.map((action, actionIndex) => <span key={`${action}-${actionIndex}`}>{formatActivity(action)}</span>)}</div>}
                    {item.artifacts?.length > 0 && <div className="chat-artifacts"><strong>{tx("生成的文件", "Generated files")}</strong>{item.artifacts.map((artifact) => <div className="chat-artifact" key={artifact.artifact_id}><div><b>{artifact.artifact_name}</b><small>{artifact.artifact_type?.toUpperCase()} · {Number(artifact.file_size || 0).toLocaleString()} {tx("字节 ·", "bytes ·")} {enumText(artifact.status)}</small></div><a href={`http://127.0.0.1:8000${artifact.download_url}`} target="_blank" rel="noreferrer">{tx("下载文件", "Download")}</a></div>)}</div>}
                  </div>
                  {item.role === "user" && <div className="user-avatar message-user-avatar">{tx("你", "You")}</div>}
                </div>
                )
              ))}
              {busy && <div className="message-row assistant"><div className="assistant-avatar">LA</div><div className="message-bubble assistant"><div className="typing"><i /><i /><i /> {tx("Main Agent 正在处理你的请求", "Main Agent is working on your request")}</div></div></div>}
            </div>
          ) : (
            <div className="welcome-state"><div className="welcome-symbol">✳</div><div className="eyebrow">MAIN AGENT</div><h1>{tx("你好，今天想处理什么？", "Hi, what would you like to work on today?")}</h1><p>{tx("可以直接提问、讨论想法，或安排 Local Agent 处理项目工作。", "Ask a question, talk through an idea, or hand project work to Local Agent.")}</p>{!activeChat && <button className="start-chat-button" onClick={() => createChat(tx("工作", "Work"))}>{tx("＋ 新建对话", "＋ New chat")}</button>}<div className="suggestion-grid"><button onClick={() => setMessage(tx("解释一下我选中的文件内容", "Explain the files I selected"))}> <span>▤</span><strong>{tx("理解文件", "Understand files")}</strong><small>{tx("勾选工作区文件后提问", "Select workspace files, then ask")}</small></button><button onClick={() => setMessage(tx("/搜索 今日 AI 相关重要新闻", "/search important AI news today"))}> <span>⌕</span><strong>{tx("搜索网页", "Search the web")}</strong><small>{tx("用 /搜索 开始一条查询", "Start a query with /search")}</small></button><button onClick={() => setMessage(tx("帮我启动一个新项目：先澄清需求，再准备完整立项方案，包含 Business、Data、Technical Scope、Readiness、任务计划和团队资源；准备好后提交一次立项审批，不要提前创建正式 Project。", "Help me start a new project: clarify the requirements first, then prepare a complete initiation package covering Business, Data and Technical Scope, Readiness, the task plan and team resources. Submit it for one approval when ready; do not create the Project before that."))}> <span>▣</span><strong>{tx("项目立项", "Start a project")}</strong><small>{tx("通过聊天准备完整项目方案", "Prepare a full project plan through chat")}</small></button><button onClick={() => setMessage(tx("帮我梳理这个想法：", "Help me organise this idea: "))}> <span>✎</span><strong>{tx("整理想法", "Organise an idea")}</strong><small>{tx("把零散内容变成清晰计划", "Turn loose notes into a clear plan")}</small></button></div></div>
          )}
        </div>

        {showScrollBottom && <button className="scroll-bottom-button" title={tx("滚动到最新消息（⌘↓）", "Scroll to the latest message (⌘↓)")} onClick={() => { const area = conversationAreaRef.current; area?.scrollTo({ top: area.scrollHeight, behavior: "smooth" }); }}>↓</button>}
        <div className="composer-wrap">
          {error && <div className="error-banner">{error}</div>}

          <form className="composer" onSubmit={sendMessage}>
            {contextFiles.length > 0 && <div className="attached-context">{tx(`本轮包含 ${contextFiles.length} 个文件：`, `${contextFiles.length} file(s) in this turn: `)}{contextFiles.map((path) => <span key={path}>{path.split("/").pop()} <button type="button" onClick={() => toggleContext(path)}>×</button></span>)}</div>}
            <textarea ref={composerTextareaRef} value={message} onChange={(event) => setMessage(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey && !event.metaKey && !event.ctrlKey && !event.nativeEvent.isComposing) { event.preventDefault(); sendMessage(); } }} placeholder={tx("向 Main Agent 描述问题或工作目标…（Enter 发送，Shift + Enter 换行）", "Describe a question or goal for the Main Agent… (Enter to send, Shift + Enter for a new line)")} rows={2} />
            <div className="composer-toolbar"><div className="tool-buttons"><button type="button" className="tool-chip" onClick={() => addToolPrefix(tx("/搜索", "/search"))} title={searchReady ? tx("插入 /搜索 工具命令", "Insert the /search command") : tx("在 Tool 页面配置网页搜索后可用", "Available once web search is set up on the Tool page")}><span className="tool-icon search-icon">⌕</span>{tx("搜索", "Search")}{!searchReady && <small>{tx("未配置", "not set up")}</small>}</button><button type="button" className={`tool-chip ${contextFiles.length ? "tool-active" : ""}`} onClick={() => chatFileInputRef.current?.click()}><span className="tool-icon">＋</span>{tx("添加文件", "Add files")}</button><button type="button" className="tool-chip context-tool" onClick={() => setShowContext((show) => !show)}>{tx("上下文管理", "Context")}</button></div><button type="submit" className="send-button" disabled={busy || (!message.trim() && !contextFiles.length)}><span>↑</span></button></div>
          </form>
          <div className="composer-foot"><span>{notice || error || tx("本地运行 · 内容保存在此设备", "Runs locally · content stays on this device")}</span><span>{tx("模型可能会出错，请检查重要结果", "Models can make mistakes. Check important results")}</span></div>
        </div>
        </>}
      </main>
    </div>
  );
}

// V2.22.11.3: the Context panel showed only what the last model call recorded, so a Chat whose recent turns
// were system notices or buttons showed "—" everywhere. When there is no record, the backend works out the
// context the next request would carry (no model call). Cached per Chat and message count.
function useContextSnapshot(chat) {
  const [snapshots, setSnapshots] = useState({});
  const key = chat?.id && !chat.last_context_report ? `${chat.id}:${(chat.messages || []).length}` : "";
  useEffect(() => {
    if (!key || snapshots[key]) return;
    let cancelled = false;
    request(`/chats/${chat.id}/context-size`).then(report => { if (!cancelled) setSnapshots(current => ({ ...current, [key]: report })); }).catch(() => {});
    return () => { cancelled = true; };
  }, [key]);
  return chat?.last_context_report || (key ? snapshots[key] : null) || null;
}

// V2.22.11.2: Workspace folders as people know them. A Project's folder is named by its id
// (workspaces/<uuid>); it is shown by the Project's name, status and date, with the id in the tooltip.
// Folders the system relies on cannot be renamed or deleted here (the Project would lose its files).
const WORKSPACE_FOLDER_TEXT = { chat_attachments: ["对话附件", "Chat attachments"], workspaces: ["项目文件", "Project files"] };
function workspaceEntryDisplay(entry, parent) {
  const plain = { label: entry.name, title: entry.name, meta: "", tag: "", fixed: false };
  if (entry.kind !== "folder") return plain;
  if (!parent && WORKSPACE_FOLDER_TEXT[entry.name]) {
    const [zh, en] = WORKSPACE_FOLDER_TEXT[entry.name];
    return { ...plain, label: tx(zh, en), meta: entry.name, title: entry.path, fixed: true };
  }
  if (parent === "workspaces" && entry.project) {
    const project = entry.project;
    return { ...plain, label: project.name || tx("未命名项目", "Unnamed Project"),
      meta: `${statusText(projectStatusLabel(project.status))} · ${formatLocalDate(project.created_at, "")}${project.short_id ? ` · #${project.short_id}` : ""}`,
      title: tx(`项目 ID：${project.id}\n文件夹：${entry.path}`, `Project ID: ${project.id}\nFolder: ${entry.path}`), fixed: true };
  }
  if (parent === "workspaces") return { ...plain, tag: tx("未关联项目", "No project"), title: entry.path };
  if (entry.name === "artifacts" && parent.startsWith("workspaces/") && parent.split("/").length === 2) {
    return { ...plain, label: tx("交付物", "Deliverables"), meta: entry.name, title: entry.path, fixed: true };
  }
  return plain;
}

// V2.22.11.0: built-in category names are stored as they are and translated only for display.
const BUILTIN_CATEGORY_TEXT = { "未分类": ["未分类", "Uncategorized"], "Uncategorised": ["未分类", "Uncategorized"], "全部对话": ["全部对话", "All chats"], Project: ["项目", "Project"], Chat: ["对话", "Chat"] };
function categoryText(name) {
  const pair = BUILTIN_CATEGORY_TEXT[name];
  return pair ? tx(pair[0], pair[1]) : name;
}
const AGENT_CATEGORY_ZH = { "Data & Analytics": "数据与分析", Development: "开发", Research: "研究", "Quality Assurance": "质量保证", Operations: "运营", Other: "其他" };
function agentCategoryText(name) {
  return tx(AGENT_CATEGORY_ZH[name] || name, name);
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
  return statusText(({ not_started: "Not Started", in_progress: "In Progress", blocked: "Blocked", under_review: "Under Review", rework_required: "Rework Required", completed: "Completed", cancelled: "Cancelled" })[status] || status || "Unknown");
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
  const [objectiveExpanded, setObjectiveExpanded] = useState(false);
  const [teamPlan, setTeamPlan] = useState(null);
  const [teamPlanBusy, setTeamPlanBusy] = useState(false);
  const [projectTeam, setProjectTeam] = useState(null);
  const [taskPlanAnalysis, setTaskPlanAnalysis] = useState(null);
  const [taskPlanVersions, setTaskPlanVersions] = useState([]);
  const [selectedTaskPlanVersion, setSelectedTaskPlanVersion] = useState(null);
  const [taskPlanVersionLoading, setTaskPlanVersionLoading] = useState(false);
  const [showPlanHistory, setShowPlanHistory] = useState(false);
  const [showCancelledTasks, setShowCancelledTasks] = useState(false);
  // Cancelled Tasks (superseded by a replan, or rejected) stay in the database for
  // history but are hidden from the Execution list unless asked for.
  const activeProjectTasks = projectTasks.filter(task => task.status !== "cancelled");
  const cancelledProjectTasks = projectTasks.filter(task => task.status === "cancelled");
  const visibleExecutionTasks = showCancelledTasks ? projectTasks : activeProjectTasks;
  const [selectedExecutionTask, setSelectedExecutionTask] = useState(null);
  const [taskDetailTab, setTaskDetailTab] = useState("steps");
  const [editingTask, setEditingTask] = useState(false);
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
  const [notice, setNotice] = useState("");

  const loadProjects = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const data = await request("/v1/projects");
      setProjects(Array.isArray(data) ? data : []);
      if (selectedProjectId && !data.some((p) => p.id === selectedProjectId)) {
        setSelectedProjectId(null); setProjectDetail(null); setProjectOverview(null); setProjectTasks([]); setSelectedProjectChat(null);
      }
    } catch (err) { setError(tx(`无法读取项目列表：${err.message}`, `Could not load the project list: ${err.message}`)); }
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
      .catch(err => { if (active) setError(tx(`无法刷新项目 Overview：${err.message}`, `Could not refresh the project overview: ${err.message}`)); });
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
  const projectContextReport = useContextSnapshot(selectedProjectChat);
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
      setError(tx(`无法读取项目详情：${err.message}`, `Could not load the project details: ${err.message}`)); setProjectDetail(null); setProjectOverview(null); setProjectTasks([]);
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
      }).catch(err => setError(tx(`无法保存最近打开的 Chat：${err.message}`, `Could not save the last opened chat: ${err.message}`)));
    } catch (err) {
      if (requestSequence === projectChatSelectionRequestRef.current) {
        setSelectedProjectChat(current => current?.id === chatId ? { ...current, loading: false } : current);
        setError(tx(`无法打开 Chat：${err.message}`, `Could not open the chat: ${err.message}`));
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
    } catch (err) { setError(tx(`无法创建 Chat：${err.message}`, `Could not create the chat: ${err.message}`)); }
  }

  async function executeProjectChatAction(action) {
    if (action.type === "project.open_folder") { await openProjectFolder(action, setError); return; }
    if (action.type === "project.download_zip") { downloadProjectZip(action.project_id); return; }
    if (action.type === "project.save_playbook") {
      await savePlaybookFromChat(action, setError);
      if (selectedProjectChat?.id && selectedProjectId) {
        const chat = await request(`/v1/projects/${selectedProjectId}/chats/${selectedProjectChat.id}`).catch(() => null);
        if (chat) setSelectedProjectChat({ ...chat, loading: false });
      }
      onChatsChanged?.();
      return;
    }
    if (action.type === "project.qa_dispute") {
      await decideQaDisputeFromChat(action, selectedProjectChat?.id, setError);
      if (selectedProjectChat?.id && selectedProjectId) {
        const chat = await request(`/v1/projects/${selectedProjectId}/chats/${selectedProjectChat.id}`).catch(() => null);
        if (chat) setSelectedProjectChat({ ...chat, loading: false });
      }
      return;
    }
    if (action.type === "project.stop") {
      if (await stopProjectFromChat(action, setError) && selectedProjectChat?.id && selectedProjectId) {
        const chat = await request(`/v1/projects/${selectedProjectId}/chats/${selectedProjectChat.id}`).catch(() => null);
        if (chat) setSelectedProjectChat({ ...chat, loading: false });
      }
      refreshExecutionOverview().catch(() => {});
      return;
    }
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
      const comment = window.prompt(tx("请描述需要的修改：", "Describe the changes required:"));
      if (comment === null || !comment.trim()) return;
      action = { ...action, comment: comment.trim() };
    }
    if (action.type === "proposal.formal_approve" || action.type === "initiation.approve") {
      const confirmed = window.confirm(action.type === "initiation.approve"
        ? tx(`批准完整的立项方案并创建正式项目？\n\n提案 ID：${action.proposal_id}\n\n这会创建已批准的基线，但不会授权执行。`, `Approve the complete Project Initiation Package and create the formal Project?\n\nProposal ID: ${action.proposal_id}\n\nThis creates the approved baseline but does not authorise execution.`)
        : tx(`确认正式批准并创建项目？\n\n${action.proposal_title || action.proposal_id}\n提案 ID：${action.proposal_id}\n\n这次批准不会授权执行。`, `Confirm formal approval and Project creation?\n\n${action.proposal_title || action.proposal_id}\nProposal ID: ${action.proposal_id}\n\nExecution will not be authorised by this approval.`));
      if (!confirmed) return;
    }
    setProjectChatBusy(true);
    try {
      const result = await request(`/chats/${selectedProjectChat.id}/actions`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: action.type, proposal_id: action.proposal_id, snapshot_hash: action.snapshot_hash || null, comment: action.comment || "" }) });
      setSelectedProjectChat(result.chat);
      await refreshProjectChats();
    } catch (err) { setError(tx(`操作失败：${err.message}`, `Action failed: ${err.message}`)); }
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
      const visual = eligible.filter(item => isVisualAttachment(item.name || item.path));
      setNotice(tx(`已上传 ${uploaded.length} 个附件并登记到全局资源库；${eligible.length} 个可用于当前 Chat 上下文${visual.length ? `（其中 ${visual.length} 个图片或 PDF 正在识别文字）` : ""}`, `Uploaded ${uploaded.length} attachment(s) to the resource library; ${eligible.length} can be used in this chat's context${visual.length ? ` (recognising the text of ${visual.length} image(s) or PDF(s))` : ""}`));
    }
    if (failures.length) setError(tx(`部分附件上传失败：${failures.join("；")}`, `Some attachments failed to upload: ${failures.join("; ")}`));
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
      setError(tx(`消息发送失败：${err.message}`, `Could not send the message: ${err.message}`));
      setSelectedProjectChat(current => current?.id === chatId ? {
        ...current,
        messages: (current.messages || []).map(item => item._local_id === assistantLocalId
          ? { ...item, content: streamedText || tx("响应中断，尚未收到完整回复。", "The response was interrupted before it was complete."), streaming: false, failed: true }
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
    const title = window.prompt(tx("重命名项目对话：", "Rename project chat:"), chat.title);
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
    if (!window.confirm(tx(`删除项目对话“${chat.title}”及其消息记录？此操作无法撤销。`, `Delete project chat “${chat.title}” and its message history? This cannot be undone.`))) return;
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
    } catch (err) { setError(tx(`上下文压缩失败：${err.message}`, `Context compaction failed: ${err.message}`)); }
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
    } catch (err) { setError(tx(`执行操作失败：${err.message}`, `Execution action failed: ${err.message}`)); }
    finally { setExecutionBusy(false); }
  }

  async function executeProjectTask(taskId) {
    setExecutionBusy(true); setError("");
    try {
      await request(`/v1/tasks/${taskId}/execute`, { method: "POST" });
      await refreshExecutionOverview();
    } catch (err) { setError(tx(`任务执行失败：${err.message}`, `Task execution failed: ${err.message}`)); }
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
    } catch (err) { setError(tx(`无法提交 Task Plan：${err.message}`, `Could not submit the Task Plan: ${err.message}`)); }
    finally { setTaskPlanBusy(false); }
  }

  async function viewTaskPlanVersion(versionId) {
    if (!selectedProjectId) return;
    setTaskPlanVersionLoading(true);
    try {
      const version = await request(`/v1/projects/${selectedProjectId}/task-plan/versions/${versionId}`);
      setSelectedTaskPlanVersion(version);
    } catch (err) { setError(tx(`无法读取 Task Plan 历史版本：${err.message}`, `Could not load the Task Plan history: ${err.message}`)); }
    finally { setTaskPlanVersionLoading(false); }
  }

  async function approveTaskPlanVersion(versionId) {
    setTaskPlanBusy(true); setError("");
    try {
      await request(`/v1/projects/${selectedProjectId}/task-plan/versions/${versionId}/approve`, { method: "POST" });
      await refreshTaskPlan();
    } catch (err) { setError(tx(`无法批准 Task Plan：${err.message}`, `Could not approve the Task Plan: ${err.message}`)); }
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
    } catch (err) { setError(tx(`无法生成团队方案：${err.message}`, `Could not generate the team plan: ${err.message}`)); }
    finally { setTeamPlanBusy(false); }
  }

  async function decideCapabilityGap(gapId, decision) {
    try {
      await request(`/v1/capability-requests/${gapId}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision, owner_note: "Reviewed by Product Owner." }) });
      const gaps = await request(`/v1/capability-requests?project_id=${encodeURIComponent(selectedProjectId)}`);
      setCapabilityGaps(Array.isArray(gaps) ? gaps : []);
    } catch (err) { setError(tx(`无法更新能力申请：${err.message}`, `Could not update the capability request: ${err.message}`)); }
  }

  async function approveTeamPlan() {
    try { const plan = await request(`/v1/projects/${selectedProjectId}/team-plan/approve`, { method: "POST" }); setTeamPlan(plan); }
    catch (err) { setError(tx(`无法批准团队方案：${err.message}`, `Could not approve the team plan: ${err.message}`)); }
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
      setNotice(tx(`团队已保存：${persisted.members?.length || 0} 名成员。`, `Team persisted: ${persisted.members?.length || 0} active members.`));
    } catch (err) { setError(tx(`无法组建项目团队：${err.message}`, `Could not form the project team: ${err.message}`)); }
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
    } catch (err) { setError(tx(`无法初始化 Project Prompt：${err.message}`, `Could not initialise the Project Prompt: ${err.message}`)); }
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
      setError(tx(`无法读取 Project Prompt v${version}：${err.message}`, `Could not load Project Prompt v${version}: ${err.message}`));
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
    } catch (err) { setError(tx(`无法保存 Project Prompt：${err.message}`, `Could not save the Project Prompt: ${err.message}`)); }
    finally { setPromptModalSaving(false); }
  }

  async function activateProjectPrompt(version = null) {
    if (!selectedProjectId) return;
    const targetVersion = Number(version || projectPrompt?.version || 0);
    if (!targetVersion) return;
    const isSwitching = Number(targetVersion) !== Number(projectPrompt?.version);
    const confirmed = window.confirm(
      isSwitching
        ? tx(`确认将 P4 Active 版本切换为 v${targetVersion}？当前 Active 版本将自动标记为 Superseded，所有 Agent 将统一使用 v${targetVersion}。`, `Switch the active P4 version to v${targetVersion}? The current active version becomes Superseded, and every Agent will use v${targetVersion}.`)
        : tx(`确认将 Project Prompt v${targetVersion} 设为 Active？激活后，该版本将作为该项目所有 Agent 的 P4 指令。`, `Make Project Prompt v${targetVersion} active? It becomes the P4 instruction for every Agent in this project.`)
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
    } catch (err) { setError(tx(`无法激活 Project Prompt：${err.message}`, `Could not activate the Project Prompt: ${err.message}`)); }
  }

  async function addProjectKnowledge() {
    if (!selectedProjectId || !knowledgeTitle.trim() || !knowledgeContent.trim()) return;
    try {
      const item = await request(`/v1/projects/${selectedProjectId}/knowledge`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ knowledge_type: knowledgeType, title: knowledgeTitle, content: knowledgeContent, source_chat_id: selectedProjectChat?.id || null, status: "active" }) });
      setProjectKnowledge(current => [item, ...current]); setKnowledgeTitle(""); setKnowledgeContent("");
    } catch (err) { setError(tx(`无法保存 Project Knowledge：${err.message}`, `Could not save Project Knowledge: ${err.message}`)); }
  }

  async function archiveProjectKnowledge(id) {
    try { await request(`/v1/projects/${selectedProjectId}/knowledge/${id}`, { method: "DELETE" }); setProjectKnowledge(current => current.filter(item => item.id !== id)); }
    catch (err) { setError(tx(`无法归档 Project Knowledge：${err.message}`, `Could not archive Project Knowledge: ${err.message}`)); }
  }

  async function approveProjectKnowledge(id) {
    try {
      const updated = await request(`/v1/projects/${selectedProjectId}/knowledge/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "active" }) });
      setProjectKnowledge(current => current.map(item => item.id === id ? updated : item));
    } catch (err) { setError(tx(`无法确认 Project Knowledge：${err.message}`, `Could not confirm Project Knowledge: ${err.message}`)); }
  }

  async function createPromptRollback(version) {
    try {
      const candidate = await request(`/v1/projects/${selectedProjectId}/prompt/rollback/${version}`, { method: "POST" });
      setProjectPrompt(candidate); setPromptDraft(candidate.content || "");
      setPromptVersions(await request(`/v1/projects/${selectedProjectId}/prompt/versions`));
    } catch (err) { setError(tx(`无法创建回滚版本：${err.message}`, `Could not create the rollback version: ${err.message}`)); }
  }

  const filtered = projects.filter((p) => {
    const haystack = `${p.name || ""} ${p.description || ""} ${p.objective || ""}`.toLowerCase();
    return haystack.includes(search.trim().toLowerCase()) && (statusFilter === "all" || projectDisplayStatus(p) === statusFilter);
  });

  if (selectedProjectId) return <div className="dashboard-page project-detail-dashboard-page">
    {error && <div className="project-error">{error}</div>}
    {notice && <div className="settings-info" onClick={() => setNotice("")}>{notice}</div>}
    {detailLoading ? <section className="project-empty">{tx("正在加载项目详情…", "Loading project details…")}</section> : projectDetail && <>
      <section className={`project-workspace-panel ${workspaceTab === "workspace" ? "is-chat-tab" : "is-project-tab"}`}>
        <div className="project-workspace-heading"><div className="project-status-heading"><div className="detail-section-label">{tx("项目状态", "PROJECT STATUS")}</div><div className="project-status-line"><span className={`status-pill ${projectStatusClass(projectDisplayStatus({ ...projectDetail, ...(executionOverview || {}) }))}`}>{projectStatusLabel(projectDisplayStatus({ ...projectDetail, ...(executionOverview || {}) }))}</span><small>{tx("最后更新：", "Last updated:")} {projectDetail?.updated_at ? formatLocalClock(projectDetail.updated_at) : "—"}</small></div></div><div className="project-header-right">{workspaceTab === "workspace" && selectedProjectChat && <button type="button" className="quiet-button project-context-toggle" onClick={() => setShowProjectContext(value => !value)}>{tx("对话上下文", "Chat Context")} {projectContextEstimate.toLocaleString()} / {projectContextBudget.toLocaleString()} <span className="context-count">{selectedProjectChat.messages?.length || 0}</span></button>}</div></div>
        {showProjectContext && selectedProjectChat && <div className="context-panel project-context-panel">
          <div className="context-panel-head"><div><strong>{tx("上下文", "Context")}</strong><small>{tx("这个项目对话本次请求的上下文。", "Current request context for this Project Chat.")}</small></div><button className="icon-button" onClick={() => setShowProjectContext(false)}>×</button></div>
          <div className="context-usage-block">
            <div className="context-usage-heading"><label>{tx("预计输入额度", "Estimated Input Budget")}</label><strong>{projectProjectedContextTokens.toLocaleString()} / {projectContextBudget.toLocaleString()} {tx("Token", "Tokens")}</strong></div>
            <div className="context-progress-track"><div className={`context-progress-fill ${projectProjectedContextPercent >= 90 ? "is-warning" : ""}`} style={{ width: `${projectProjectedContextPercent}%` }} /></div>
            <div className="context-progress-meta"><span>{tx("预计用量：", "Estimated usage:")} {projectProjectedContextPercent}%</span><span>{tx("剩余：", "Remaining:")} {Math.max(0, projectContextBudget - projectProjectedContextTokens).toLocaleString()}</span></div>
            <div className="context-draft-estimate">{tx("草稿输入：约", "Draft input: ~")}{projectDraftTokensEstimate.toLocaleString()} {tx("Token（估算）", "tokens (estimate)")}</div>
          </div>
          <div className="context-category-list">
            <div className="context-category-row"><span><i className="context-category-dot system-dot" />{tx("系统上下文", "System Context")}</span><strong>{projectContextCategories.system_context_tokens?.toLocaleString?.() ?? "—"} {tx("Token", "tokens")}</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot project-dot" />{tx("项目上下文", "Project Context")}</span><strong>{projectContextCategories.project_context_tokens?.toLocaleString?.() ?? "—"} {tx("Token", "tokens")}</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot dynamic-dot" />{tx("会话 / 任务上下文（P5）", "Session / Task Context (P5)")}</span><strong>{projectContextCategories.session_context_tokens?.toLocaleString?.() ?? "0"} {tx("Token", "tokens")}</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot dynamic-dot" />{tx("当前对话上下文", "Current Chat Context")}</span><strong>{projectContextCategories.current_chat_context_tokens?.toLocaleString?.() ?? projectContextCategories.dynamic_context_tokens?.toLocaleString?.() ?? "—"} {tx("Token", "tokens")}</strong></div>
            <div className="context-category-row"><span><i className="context-category-dot retrieved-dot" />{tx("检索到的上下文（其他对话）", "Retrieved Context (other Chats)")}</span><strong>{projectContextCategories.retrieved_context_tokens?.toLocaleString?.() ?? "0"} {tx("Token", "tokens")}</strong></div>
          </div>
          <div className="context-grid">
            <div><label>{tx("对话消息", "Chat Messages")}</label><span>{selectedProjectChat.messages?.length || 0}</span></div>
            <div><label>{tx("已发送消息", "Messages Sent")}</label><span>{projectContextReport?.messages_sent ?? "—"}</span></div>
            <div><label>{tx("对话摘要", "Chat Summary")}</label><span>{projectContextReport?.summary_included ? tx("已使用", "Used") : tx("未使用", "Not used")}</span></div>
            <div><label>{tx("跨对话记忆", "Cross-chat Memory")}</label><span>{projectContextReport?.cross_chat_context_included ? tx("已检索", "Retrieved") : tx("未检索", "Not retrieved")}</span></div>
            <div><label>{tx("预计输入 Token", "Estimated Input Tokens")}</label><span>{projectContextReport?.estimated_request_tokens?.toLocaleString?.() ?? "—"}</span></div>
            <div><label>{tx("实际输入 Token", "Actual Input Tokens")}</label><span>{projectContextReport?.actual_input_tokens?.toLocaleString?.() ?? tx("暂无", "Not available")}</span></div>
            <div><label>{tx("实际输出 Token", "Actual Output Tokens")}</label><span>{projectContextReport?.actual_output_tokens?.toLocaleString?.() ?? tx("暂无", "Not available")}</span></div>
            <div><label>{tx("应用额度", "Application Budget")}</label><span>{projectContextBudget.toLocaleString()}</span></div>
          </div>
          <div className="context-compact-row"><div><strong>{tx("压缩到最小", "Compact to Minimum")}</strong><small>{tx("把较早的消息总结成摘要，保留原始对话记录。", "Summarize older messages and preserve the original chat history.")}</small></div><button className="primary-button compact-action" disabled={projectCompacting || !(selectedProjectChat.messages?.length)} onClick={compactProjectChat}>{projectCompacting ? tx("正在压缩…", "Compacting…") : tx("压缩到最小", "Compact to Minimum")}</button></div>
          {projectCompactionResult && <div className="context-compact-result"><strong>{projectCompactionResult.status === "already_minimized" ? tx("上下文已经是最小", "Context is already at minimum") : projectCompactionResult.status === "no_savings" ? tx("无法再减少 Token", "No further token reduction") : tx(`压缩完成 · 摘要 V${projectCompactionResult.summary_version}`, `Compaction complete · Summary V${projectCompactionResult.summary_version}`)}</strong><span>{Number(projectCompactionResult.tokens_before || 0).toLocaleString()} → {Number(projectCompactionResult.tokens_after || 0).toLocaleString()} {tx("预计 Token", "estimated tokens")}</span></div>}
        </div>}
        <div className="project-workspace-tabs">{[["workspace",tx("工作区", "Workspace")],["overview",tx("概览", "Overview")],["execution",tx("执行", "Execution")],["team",tx("团队", "Team")],["prompt",tx("项目提示词", "Project Prompt")],["knowledge",tx("知识", "Knowledge")]].map(([key,label]) => <button key={key} className={workspaceTab === key ? "active" : ""} onClick={() => setWorkspaceTab(key)}>{label}</button>)}</div>
        {["overview", "prompt", "knowledge"].includes(workspaceTab) && <div className="project-context-overview" aria-label={tx("项目上下文概览", "Project context overview")}>
          <div className="project-context-overview-title"><div><strong>{tx("项目上下文", "Project Context")}</strong><small>{tx("项目级知识和指令 · 不占对话请求额度", "Project-level knowledge and instructions · not a Chat request budget")}</small></div><span>{tx("项目级", "PROJECT LEVEL")}</span></div>
          <div className="project-context-overview-metrics">
            <div><span>{tx("项目提示词（P4）", "Project Prompt (P4)")}</span><strong>{Math.ceil(((projectPrompt?.content || "").length || 0) / 4).toLocaleString()} <small>{tx("预计 Token", "est. tokens")}</small></strong><em>{projectPrompt?.active_version ? tx(`生效 v${projectPrompt.active_version}`, `Active v${projectPrompt.active_version}`) : projectPrompt?.version ? tx(`候选 v${projectPrompt.version} · ${projectPrompt.status || "review"}`, `Candidate v${projectPrompt.version} · ${projectPrompt.status || "review"}`) : tx("没有生效的提示词", "No active prompt")}</em></div>
            <div><span>{tx("项目知识（P5）", "Project Knowledge (P5)")}</span><strong>{Math.ceil(projectKnowledge.filter(item => item.status === "active").reduce((total, item) => total + (item.title || "").length + (item.content || "").length, 0) / 4).toLocaleString()} <small>{tx("预计 Token", "est. tokens")}</small></strong><em>{projectKnowledge.filter(item => item.status === "active").length} {tx("条生效 ·", "active ·")} {projectKnowledge.filter(item => item.status === "proposed").length} {tx("条待确认", "proposed items")}</em></div>
            <div><span>{tx("项目知识记录", "Project Knowledge Records")}</span><strong>{projectKnowledge.length.toLocaleString()} <small>{tx("条", "items")}</small></strong><em>{tx("生效、待确认和已归档的记录", "Active, proposed and archived records")}</em></div>
          </div>
        </div>}
        {workspaceTab === "workspace" && <div className="project-chat-workspace project-chat-workspace-live">
          <aside className="project-chat-list"><div className="project-chat-list-header"><div className="project-chat-list-heading"><strong>{tx("对话列表", "Chat List")}</strong><span>{projectChats.length}</span></div><button type="button" className="project-chat-create-button" onClick={createProjectChat} title={tx("在这个项目里新建对话", "Create a new chat in this Project")}>{tx("＋ 新建对话", "＋ New Chat")}</button></div>
            {projectChats.length ? projectChats.map(chat => <div key={chat.id} role="button" tabIndex={0} className={`project-chat-list-item ${selectedProjectChat?.id === chat.id ? "current" : ""}`} onClick={() => selectProjectChat(chat.id)} onKeyDown={event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); selectProjectChat(chat.id); } }}>
              <div className="project-chat-open"><strong>{chat.is_pinned ? "◆ " : ""}{chat.title}</strong><small>{chat.message_count || 0} {tx("条消息 ·", "messages ·")} {formatLocalTime(chat.updated_at)}</small></div>
              <details className="project-chat-more-menu" onClick={event => event.stopPropagation()}><summary title={tx("更多操作", "More actions")} onKeyDown={event => event.stopPropagation()}>···</summary><div className="project-chat-more-popover">
                <button onClick={event => { event.stopPropagation(); toggleProjectChatPin(chat); }}>{chat.is_pinned ? tx("取消置顶", "Unpin") : tx("置顶", "Pin")}</button>
                <button onClick={event => { event.stopPropagation(); renameProjectChat(chat); }}>{tx("重命名", "Rename")}</button>
                <button className="danger" onClick={event => { event.stopPropagation(); deleteProjectChat(chat); }}>{tx("删除", "Delete")}</button>
              </div></details>
            </div>) : <div className="project-empty compact">{tx("还没有对话。新建一个项目对话开始吧。", "No chats yet. Create a project chat to start.")}</div>}
          </aside>
          <section className="project-chat-window">
            {!selectedProjectChat ? <div className="project-chat-preview"><div className="project-chat-preview-icon">▤</div><strong>{projectChats.length ? tx("选择一个对话继续", "Select a chat to continue") : tx("还没有项目对话", "No project chats yet")}</strong><p>{tx("从列表里选一个对话，或者点左侧“新建对话”，在这个项目里开始对话。", "Choose a chat from the list, or use New Chat on the left to start a conversation in this Project.")}</p></div> : <>
              <div className="project-chat-window-header"><div><strong>{selectedProjectChat.title}</strong><small>{selectedProjectChat.messages?.length || 0} {tx("条消息 · 项目对话", "messages · Project conversation")}</small></div></div>
              <div className="project-chat-messages" ref={projectChatMessagesRef}>{selectedProjectChat.loading ? <div className="project-chat-loading">{tx("正在加载对话…", "Loading conversation…")}</div> : (selectedProjectChat.messages || []).filter(item => item.role !== "tool" && !(item.role === "assistant" && item.tool_calls?.length)).map((item, index) => <div key={`${item.created_at || index}-${index}`} className={`project-chat-message ${item.role}`}><div className="project-chat-message-role">{item.role === "assistant" ? "Local Agent" : tx("你", "You")}</div><div className="project-chat-message-content"><MarkdownContent content={item.content} />{item.context_files?.length > 0 && <div className="message-attachments">{item.context_files.map(path => <a key={path} href={`${API}/attachments/download?path=${encodeURIComponent(path)}`} target="_blank" rel="noreferrer">▤ {path.split(/[\\/]/).pop()}</a>)}</div>}{item.streaming && <small> {tx("· Main Agent 正在生成…", "· Main Agent is writing…")}</small>}{item.failed && <small className="failed"> {tx("· 发送失败", "· Failed to send")}</small>}</div>{item.ui_confirmation?.kind === "initiation_package_confirmation" && <InitiationPackageCard confirmation={item.ui_confirmation} actions={item.ui_actions || []} busy={projectChatBusy} onAction={executeProjectChatAction}/>}{item.ui_confirmation?.kind === "proposal_confirmation" && <ProposalConfirmationCard confirmation={item.ui_confirmation} actions={item.ui_actions || []} busy={projectChatBusy} onAction={executeProjectChatAction} />}{!item.ui_confirmation && item.ui_actions?.length > 0 && <div className="chat-action-panel">{item.ui_actions.map((action, actionIndex) => <button key={`${action.type}-${actionIndex}`} className={`chat-action-button${action.type === "project.stop" ? " danger" : ""}`} disabled={projectChatBusy} onClick={() => executeProjectChatAction(action)}>{action.label}</button>)}</div>}{item.artifacts?.length > 0 && <div className="chat-artifacts"><strong>{tx("生成的文件", "Generated files")}</strong>{item.artifacts.map(artifact => <div className="chat-artifact" key={artifact.artifact_id}><div><b>{artifact.artifact_name}</b><small>{artifact.artifact_type?.toUpperCase()} · {Number(artifact.file_size || 0).toLocaleString()} {tx("字节", "bytes")}</small></div><a href={`http://127.0.0.1:8000${artifact.download_url}`} target="_blank" rel="noreferrer">{tx("下载", "Download")}</a></div>)}</div>}</div>)}{projectChatBusy && <div className="project-chat-typing">{tx("Main Agent 正在回复…", "Main Agent is responding…")}</div>}</div>
              <form className="project-chat-composer" onSubmit={sendProjectChatMessage}>
                <input ref={projectChatFileInputRef} type="file" multiple hidden onChange={event => { uploadProjectChatAttachments(event.target.files); event.target.value = ""; }} />
                {projectChatAttachments.length > 0 && <div className="project-chat-attached-context">{tx("附件：", "Attachments: ")}{projectChatAttachments.map(item => <span key={item.path}>{item.filename || item.name || item.path.split(/[\\\\/]/).pop()} <button type="button" aria-label={tx("移除附件", "Remove attachment")} onClick={() => setProjectChatAttachments(current => current.filter(file => file.path !== item.path))}>×</button></span>)}</div>}
                <div className="project-chat-composer-row"><button type="button" className="project-chat-attach" onClick={() => projectChatFileInputRef.current?.click()} title={tx("添加附件", "Add attachment")}>{tx("＋ 附件", "＋ Attach")}</button><textarea value={projectChatDraft} onChange={event => setProjectChatDraft(event.target.value)} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); sendProjectChatMessage(); } }} placeholder={tx("就这个项目给 Main Agent 发消息…", "Message Main Agent about this Project…")} rows={2} /><button type="submit" disabled={projectChatBusy || !projectChatDraft.trim()}>{tx("发送 ↑", "Send ↑")}</button></div>
              </form>
            </>}
          </section>
        </div>}
      </section>
      {workspaceTab === "overview" && <div className="project-overview-stack">
        <section className="project-detail-overview">
          <div className="project-overview-identity"><div><div className="detail-section-label">{tx("项目目标", "PROJECT OBJECTIVE")}</div><p className={`project-objective ${objectiveExpanded ? "" : "is-clamped"}`}>{projectDetail.objective || projectDetail.description || tx("还没有记录目标。", "No objective has been recorded.")}</p>{String(projectDetail.objective || projectDetail.description || "").length > 220 && <button type="button" className="text-toggle" onClick={() => setObjectiveExpanded(value => !value)}>{objectiveExpanded ? tx("收起", "Collapse") : tx("展开全文", "Show all")}</button>}{objectiveExpanded && projectDetail.description && projectDetail.objective && projectDetail.description.trim() !== projectDetail.objective.trim() && <p className="project-description">{projectDetail.description}</p>}</div><div className="project-overview-badges"><button type="button" className="secondary-action project-zip-button" onClick={() => downloadProjectZip(selectedProjectId)}>⇩ {tx("全部下载（ZIP）", "Download all (ZIP)")}</button><span className={`status-pill status-${projectDetail.status}`}>{statusText(projectStatusLabel(projectDetail.status))}</span><span className="status-pill">{projectDetail.status === "completed" ? "delivered" : (projectOverview?.lifecycle?.lifecycle_status?.replaceAll("_", " ") || tx("未记录生命周期", "Lifecycle not recorded"))}</span></div></div>
          <div className="project-detail-metrics"><div><span>{tx("优先级", "Priority")}</span><strong>{enumText(projectDetail.priority || "—")}</strong></div><div><span>{tx("任务", "Tasks")}</span><strong>{projectOverview?.tasks?.total ?? projectDetail.task_count ?? projectTasks.filter(t => t.status !== "cancelled").length}</strong></div><div><span>{tx("已完成", "Completed")}</span><strong>{projectOverview?.tasks?.by_status?.completed ?? projectDetail.completed_task_count ?? projectTasks.filter(t => t.status === "completed").length}</strong></div><div><span>{tx("任务进度", "Task Progress")}</span><strong>{projectDetail.task_progress ?? 0}%</strong></div></div>
          <div className="project-progress-track"><i style={{ width: `${Math.max(0, Math.min(100, projectDetail.task_progress || 0))}%` }} /></div>
          <div className="project-dates"><span>{tx("基线截止", "Baseline due")} <b>{projectDetail.baseline_due_date || "—"}</b></span><span>{tx("当前截止", "Current due")} <b>{projectDetail.current_due_date || "—"}</b></span><span>{tx("预计截止", "Forecast due")} <b>{projectDetail.forecast_due_date || "—"}</b></span></div>
        </section>
        <section className="project-overview-grid">
          <article className="project-overview-card"><div className="project-overview-card-title"><strong>{tx("任务状态", "Task Status")}</strong><span>{projectOverview?.tasks?.total ?? 0} {tx("共计", "total")}{projectOverview?.tasks?.cancelled ? tx(`（另有 ${projectOverview.tasks.cancelled} 个已取消）`, ` (+${projectOverview.tasks.cancelled} cancelled)`) : ""}</span></div>{["not_started","in_progress","blocked","under_review","rework_required","completed","cancelled"].map(status => { const count = Number(projectOverview?.tasks?.by_status?.[status] || 0); return <div className="project-status-breakdown" key={status}><span>{taskStatusLabel(status)}</span><strong>{count}</strong></div>; })}</article>
          <article className="project-overview-card"><div className="project-overview-card-title"><strong>{tx("项目资源", "Project Resources")}</strong><span>{tx("当前记录", "Current records")}</span></div><div className="project-overview-stat"><strong>{Math.max(projectOverview?.team?.member_count ?? 0, projectOverview?.team?.assigned_specialist_count ?? 0)}</strong><span>{tx("已分配的 Specialist", "Assigned specialists")}</span></div><div className="project-overview-stat"><strong>{projectOverview?.conversations?.chat_count ?? 0}</strong><span>{tx("项目对话", "Project conversations")}</span></div><div className="project-overview-stat"><strong>{Object.values(projectOverview?.execution_runs || {}).reduce((sum, value) => sum + Number(value || 0), 0)}</strong><span>{tx("已记录的执行批次", "Execution runs recorded")}</span></div>{projectOverview?.team && <small className="project-overview-muted">{projectOverview.team.name} · {enumText(projectOverview.team.status)}</small>}</article>
          <article className="project-overview-card"><div className="project-overview-card-title"><strong>{tx("计划与里程碑", "Planning & Milestones")}</strong><span>{projectOverview?.latest_task_plan ? tx(`计划 v${projectOverview.latest_task_plan.version}`, `Plan v${projectOverview.latest_task_plan.version}`) : tx("没有任务计划", "No task plan")}</span></div>{projectOverview?.latest_task_plan ? <><div className="project-overview-stat"><strong>{enumText(projectOverview.latest_task_plan.status)}</strong><span>{tx("最新任务计划状态", "Latest task plan status")}</span></div><p className="project-overview-muted">{projectOverview.latest_task_plan.change_summary || tx("没有记录修改摘要。", "No change summary recorded.")}</p></> : <p className="project-overview-muted">{tx("还没有记录任务计划。", "A task plan has not been recorded yet.")}</p>}{projectOverview?.milestones?.length > 0 ? <div className="project-overview-muted">{projectOverview.milestones.length} {tx("个里程碑在已批准的基线中。", "proposal milestone(s) in the approved baseline.")}</div> : <div className="project-overview-muted">{tx("这个项目基线没有关联里程碑记录。", "No milestone records are linked to this project baseline.")}</div>}</article>
          <article className="project-overview-card"><div className="project-overview-card-title"><strong>{tx("需要处理", "Needs Attention")}</strong><span>{projectOverview?.pending_approvals?.length || 0}</span></div>{projectOverview?.pending_approvals?.length ? projectOverview.pending_approvals.map(item => <div className="project-overview-event" key={item.id}><strong>{item.subject_type.replaceAll("_", " ")}</strong><small>{item.created_at ? formatLocalTime(item.created_at) : tx("待批准", "Pending approval")}</small></div>) : <p className="project-overview-muted">{tx("这个项目没有待批准的事项。", "No pending approvals associated with this project were found.")}</p>}</article>
          <article className="project-overview-card project-overview-events"><div className="project-overview-card-title"><strong>{tx("最近的项目动态", "Recent Project Activity")}</strong><span>{projectOverview?.recent_events?.length || 0} {tx("条事件", "events")}</span></div>{projectOverview?.recent_events?.length ? projectOverview.recent_events.map(event => <div className="project-overview-event" key={event.id}><strong>{String(event.action || "event").replaceAll(".", " · ").replaceAll("_", " ")}</strong><small>{event.actor_type || "system"} · {formatLocalTime(event.created_at, "")}</small></div>) : <p className="project-overview-muted">{tx("还没有项目动态。", "No project activity has been recorded yet.")}</p>}</article>
        </section>
      </div>}
      {workspaceTab === "team" && <section className="project-task-section">
        <div className="section-title-row"><div><h2>{tx("项目团队", "Project Team")}</h2><p>{tx("分配到这个项目任务的 Specialist。执行时自动更新；所有 Specialist 在 Agent 页面管理。", "Specialists assigned to this Project's Tasks. Updates automatically during execution; manage all Specialists on the Agents page.")}</p></div><button className="secondary-action" onClick={refreshExecutionOverview} disabled={executionBusy}>{tx("刷新团队", "Refresh Team")}</button></div>
        <h3>{tx("已分配的 Specialist", "Assigned Specialists")}</h3>
        {(projectTeam?.assigned_specialists || []).length ? <div className="project-task-table team-assignment-table"><div className="project-task-row project-task-header"><span>Specialist</span><span>{tx("角色", "Role")}</span><span>{tx("分配的任务", "Assigned Tasks")}</span><span>{tx("Agent 状态", "Agent Status")}</span></div>{projectTeam.assigned_specialists.map(agent => <div className="project-task-row" key={agent.agent_id}><div className="task-name-cell" title={agent.agent_id}><strong>{agent.agent_name}</strong></div><span>{agent.agent_role || "Specialist"}</span><div className="team-assigned-tasks"><span className="team-assigned-count">{agent.assigned_task_count}</span><ul>{(agent.assigned_tasks || []).map(task => <li key={task.id} title={task.name}><i className={`task-status-dot task-${task.status}`} />{task.name}</li>)}</ul></div><span>{enumText(agent.agent_status)}</span></div>)}</div> : <div className="project-empty compact">{tx("还没有保存的 Specialist 任务分配。可用的 Specialist 列在上面；后端确认分配后，任务才会显示在这里。", "No active Specialist task assignments have been persisted. Available Specialists are listed above; tasks will appear here only after the backend confirms their assignments.")}</div>}
        {projectTeam?.team && <><h3>{tx("正式团队", "Formal Team")}</h3><div className="project-team-persisted"><div className="section-title-row"><div><strong>{projectTeam.team.name}</strong><p>{projectTeam.members?.filter(member => member.status === "active").length || 0} {tx("名正式成员", "active formal members")}</p></div><span className={`status-pill status-${projectTeam.team.status}`}>{enumText(projectTeam.team.status)}</span></div>{(projectTeam.members || []).map(member => <div className="project-team-member" key={member.id}><strong>{member.agent_name || member.agent_id}</strong><span>{member.role}</span><small>{member.responsibilities || member.selection_rationale}</small><em>{enumText(member.status)}</em></div>)}</div></>}
        {teamPlan && <><h3>{tx("资源分析", "Resource Analysis")}</h3><div className="project-prompt-meta">{tx("计划 v", "Plan v")}{teamPlan.version} · {enumText(teamPlan.status)} · {teamPlan.analysis_method} · {teamPlan.model_used || "—"}</div>{teamPlan.project_summary && <p className="project-objective">{teamPlan.project_summary}</p>}{(teamPlan.capability_gaps || []).length > 0 && (teamPlan.capability_gaps || []).map(gap => <div className="project-error" key={gap.gap_id}><strong>{gap.gap_type}: {gap.required_capability}</strong><p>{gap.reason}</p><small>{gap.recommendation}</small></div>)}</>}
      </section>}
      {workspaceTab === "execution" && <section className="project-task-section project-execution-section">
        <div className="section-title-row"><div><h2>{tx("执行", "Execution")}</h2><p>{tx("项目进度、后台运行状态和当前任务计划。", "Project progress, background runtime and the current Task Plan.")}</p></div><button className="secondary-action" onClick={refreshExecutionOverview} disabled={executionBusy}>{tx("刷新", "Refresh")}</button></div>
        <section className="execution-overview-panel"><div className="execution-section-heading"><strong>{tx("概览", "Overview")}</strong><span>{executionOverview?.task_total ?? activeProjectTasks.length} {tx("任务", "Tasks")}</span></div><div className="execution-kpi-grid"><div><strong>{executionOverview?.task_total ?? activeProjectTasks.length}</strong><span>{tx("任务总数", "Total Tasks")}</span></div><div><strong>{executionOverview?.completed_tasks ?? 0}</strong><span>{tx("已完成", "Completed")}</span></div><div><strong>{executionOverview?.task_counts?.in_progress ?? 0}</strong><span>{tx("进行中", "In Progress")}</span></div><div><strong>{executionOverview?.task_counts?.not_started ?? 0}</strong><span>{tx("待处理", "Pending")}</span></div></div><div className="execution-progress-meta"><span>{tx("任务完成度", "Task Completion")}</span><strong>{executionOverview?.progress_percent ?? 0}%</strong></div><div className="execution-progress-track"><span style={{ width: `${Math.max(0, Math.min(100, Number(executionOverview?.progress_percent || 0)))}%` }} /></div></section>
        <section className="project-qa-panel"><div className="execution-section-heading"><strong>{tx("项目 QA", "Project QA")}</strong><span>{(executionOverview?.qa_reviews || []).filter(item => !item.task_id).length} {tx("项项目级审查", "project-level reviews")}</span></div>{(executionOverview?.qa_reviews || []).filter(item => !item.task_id).length ? (executionOverview.qa_reviews.filter(item => !item.task_id).slice(0,4).map(item => <article className="project-qa-review-row" key={item.id}><div><strong>{item.test_level} · {enumText(item.status)}</strong><small>{item.reviewer_name || "QA Agent"} · {formatLocalTime(item.created_at)}</small></div><p>{item.summary || tx("没有记录摘要。", "No summary recorded.")}</p></article>)) : <p className="runtime-monitor-note">{tx("还没有集成、系统、回归或最终交付的 QA 记录。", "No integration, system, regression or final delivery QA records yet.")}</p>}</section>
        <section className="runtime-monitor-panel"><div className="execution-section-heading"><strong>{tx("运行监控", "Runtime Monitor")}</strong><span className={`runtime-health ${executionOverview?.dispatch_worker_running ? "is-running" : "is-idle"}`}>{executionOverview?.dispatch_worker_running ? tx("后台进程运行中", "Worker Running") : executionOverview?.latest_run?.status === "paused" ? tx("已暂停", "Paused") : executionOverview?.latest_run?.status === "failed" ? tx("失败", "Failed") : executionOverview?.active_run ? tx("执行中", "Run Active") : tx("空闲", "Idle")}</span></div><div className="runtime-monitor-grid"><div><span>{tx("调度器", "Orchestrator")}</span><strong>{executionOverview?.dispatch_worker_running ? tx("运行中", "Running") : executionOverview?.latest_run?.status === "paused" ? tx("已暂停", "Paused") : executionOverview?.latest_run?.status === "failed" ? tx("失败", "Failed") : executionOverview?.active_run ? tx("活跃", "Active") : tx("空闲", "Idle")}</strong></div><div><span>{tx("正在执行的作业", "Active Execution Jobs")}</span><strong>{(executionOverview?.recent_executions || []).filter(item => ["queued", "starting", "running", "in_progress", "waiting", "retrying"].includes(String(item.execution_status).toLowerCase())).length}</strong></div><div><span>{tx("工作中的 Agent", "Agents Working")}</span><strong>{(projectTeam?.assigned_specialists || []).filter(agent => String(agent.agent_status).toLowerCase() === "busy").length}</strong></div><div><span>{tx("排队 / 待处理任务", "Queue / Pending Tasks")}</span><strong>{executionOverview?.task_counts?.not_started ?? 0}</strong></div><div><span>{tx("模型运行", "Model Runtime")}</span><strong>{executionOverview?.dispatch_worker_running ? tx("后台进程可能正在调用模型", "Worker may be invoking model") : tx("未观察到 / 空闲", "Not observed / idle")}</strong></div><div><span>{tx("运行模式", "Runtime Mode")}</span><strong>{executionOverview?.execution_mode === "single_model_serial" ? tx("串行", "Serial") : executionOverview?.execution_mode || "—"}</strong></div></div><p className="runtime-monitor-note">{tx("运行指标基于已保存的执行状态和后台进程是否可用。模型已卸载或空闲本身并不代表失败。", "Runtime indicators are based on persisted execution state and worker availability. Model unloaded/idle does not by itself indicate failure.")}</p></section>
        {!executionOverview?.active_project_prompt && !["completed", "cancelled"].includes(projectDetail?.status) && <div className="project-error"><strong>{tx("项目提示词（P4）尚未生效。", "Project Prompt (P4) is not active.")}</strong><p>{tx("负责人开始执行时，初始 P4 基线会自动生效。", "The initial P4 baseline is activated automatically when the Product Owner starts execution.")}</p></div>}
        <div className="page-actions">{!(executionOverview?.task_total > 0 && executionOverview?.completed_tasks === executionOverview?.task_total) && (executionOverview?.dispatch_worker_running || executionOverview?.active_run || ["paused", "failed"].includes(executionOverview?.latest_run?.status)) ? <ExecutionRunToggle overview={executionOverview} projectId={selectedProjectId} conversationId={selectedProjectChat?.id} onDone={() => refreshExecutionOverview().catch(() => {})} /> : <button className="primary-action" disabled={executionBusy || !executionOverview?.active_project_prompt || !["formal_project_approved", "execution_authorized", "in_progress"].includes(executionOverview?.lifecycle_status) || (executionOverview?.task_total > 0 && executionOverview?.completed_tasks === executionOverview?.task_total)} onClick={() => runExecutionAction(`/v1/projects/${selectedProjectId}/execution/start`)}>{executionBusy ? tx("正在启动…", "Starting…") : executionOverview?.task_total > 0 && executionOverview?.completed_tasks === executionOverview?.task_total ? tx("项目任务已完成", "Project Tasks Completed") : (executionOverview?.active_run || executionOverview?.latest_run?.status === "paused") ? tx("继续执行项目", "Continue Project Execution") : tx("开始执行项目", "Start Project Execution")}</button>}<span className="prototype-note">{tx("后台执行状态会自动刷新。刷新不会产生动态记录。", "Background execution status refreshes automatically. Polling does not create activity logs.")}</span></div>
        <section className="task-plan-panel"><div className="task-plan-panel-heading"><div><h3>{tx("任务计划", "Task Plan")}</h3><small>{tx("当前计划 · 最新任务基线", "Current plan · latest task baseline")}</small></div><button type="button" className="secondary-action" onClick={() => setShowPlanHistory(value => !value)}>{showPlanHistory ? tx("隐藏修改历史", "Hide Change History") : tx("计划修改历史", "Plan Change History")}</button></div>
          {showPlanHistory && <div className="task-plan-history-inline">{taskPlanVersions.length ? taskPlanVersions.map(version => <button type="button" className="task-plan-history-item" key={version.id} onClick={() => viewTaskPlanVersion(version.id)} disabled={taskPlanVersionLoading}><strong>{tx("修改", "Change")} {version.version}</strong><span>{formatLocalTime(version.created_at, "")}</span><small>{version.change_summary || version.status || tx("计划已更新", "Plan updated")}</small></button>) : <p>{tx("没有计划修改历史。", "No plan change history available.")}</p>}</div>}
          {taskPlanAnalysis && <div className="task-plan-analysis task-plan-analysis-compact"><span>{tx("依赖：", "Dependencies:")} {taskPlanAnalysis.dependency_count}</span><span>{taskPlanAnalysis.has_dependency_cycle ? tx("检测到循环依赖", "Dependency cycle detected") : tx("依赖关系有效", "Dependency graph valid")}</span><span>{taskPlanAnalysis.unassigned_task_ids?.length || 0} {tx("未分配", "unassigned")}</span></div>}
          {projectDetail?.planning_approach ? <details className="planning-approach" open><summary>{tx("整体方案", "Overall approach")}</summary><p>{projectDetail.planning_approach}</p></details> : null}{cancelledProjectTasks.length ? <div className="cancelled-task-toggle"><button type="button" className="link-button" onClick={() => setShowCancelledTasks(value => !value)}>{showCancelledTasks ? tx(`隐藏 ${cancelledProjectTasks.length} 个已取消的任务`, `Hide ${cancelledProjectTasks.length} cancelled Task${cancelledProjectTasks.length === 1 ? "" : "s"}`) : tx(`显示 ${cancelledProjectTasks.length} 个已取消的任务（旧计划或已拒绝）`, `Show ${cancelledProjectTasks.length} cancelled Task${cancelledProjectTasks.length === 1 ? "" : "s"} (earlier plan or rejected)`)}</button></div> : null}{visibleExecutionTasks.length ? <div className="project-task-table execution-task-table"><div className="project-task-row project-task-header"><span>{tx("任务", "Task")}</span><span>{tx("分配的 Agent", "Assigned Agent")}</span><span>{tx("开始时间", "Start Time")}</span><span>{tx("结束时间", "End Time")}</span><span>{tx("状态", "Status")}</span></div>{visibleExecutionTasks.map(task => <button type="button" className={`project-task-row execution-task-row${task.status === "cancelled" ? " is-cancelled" : ""}`} key={task.id} onClick={() => { setSelectedExecutionTask(task); setTaskDetailTab("steps"); setEditingTask(false); }}><div className="task-name-cell"><strong>{task.name}</strong><small>{task.description || task.completion_criteria}</small></div><span>{task.assigned_agent || tx("未分配", "Unassigned")}</span><span>{formatLocalTime(task.actual_start || task.planned_start)}</span><span>{formatLocalTime(task.actual_completion || (task.status === "completed" ? task.updated_at : null) || task.planned_due)}</span><span className="task-status-stack"><span><i className={`task-status-dot task-${task.status}`} />{taskStatusLabel(task.status)}</span>{task.qa_required ? <small className={`qa-inline-status qa-${task.qa_status || "not_tested"}`}>{tx("QA：", "QA:")} {String(task.qa_status || "not_tested").replaceAll("_", " ")}</small> : null}</span></button>)}</div> : <div className="project-empty compact">{tx("还没有保存的项目任务。请让 Main Agent 继续准备项目；任务计划在项目对话里完成。", "No Project Tasks have been persisted. Ask Main Agent to continue project preparation; task planning is handled through the Project conversation.")}</div>}
        </section>
      </section>}
      {selectedExecutionTask && <div className="task-plan-version-backdrop" role="presentation" onClick={() => setSelectedExecutionTask(null)}><section className="task-detail-modal" role="dialog" aria-modal="true" aria-label={tx(`任务详情：${selectedExecutionTask.name}`, `Task details: ${selectedExecutionTask.name}`)} onClick={event => event.stopPropagation()}><header><div><span>{tx("任务详情", "TASK DETAIL")}</span><h2>{selectedExecutionTask.name}</h2><p>{selectedExecutionTask.assigned_agent || tx("未分配", "Unassigned")} · {taskStatusLabel(selectedExecutionTask.status)}</p></div><button className="icon-button" onClick={() => setSelectedExecutionTask(null)} aria-label={tx("关闭", "Close")}>×</button></header><nav className="task-detail-tabs"><button className={taskDetailTab === "steps" ? "active" : ""} onClick={() => setTaskDetailTab("steps")}>{tx("步骤", "Steps")}</button><button className={taskDetailTab === "jobs" ? "active" : ""} onClick={() => setTaskDetailTab("jobs")}>{tx("执行作业", "Execution Jobs")}</button><button className={taskDetailTab === "qa" ? "active" : ""} onClick={() => setTaskDetailTab("qa")}>{tx("QA 与测试", "QA & Tests")}</button><button className={taskDetailTab === "results" ? "active" : ""} onClick={() => setTaskDetailTab("results")}>{tx("结果", "Results")}</button></nav><div className="task-detail-content">{taskDetailTab === "steps" && editingTask && <TaskEditForm task={selectedExecutionTask} onCancel={() => setEditingTask(false)} onSaved={async (updated) => { setEditingTask(false); if (updated?.id) setSelectedExecutionTask(current => ({ ...current, ...updated })); await refreshExecutionOverview().catch(() => {}); }} />}{taskDetailTab === "steps" && !editingTask && <><div className="task-detail-actions"><button className="secondary-action" onClick={() => setEditingTask(true)} disabled={selectedExecutionTask.status === "in_progress"} title={selectedExecutionTask.status === "in_progress" ? tx("任务正在运行，先停止执行", "The task is running; stop the execution first") : ""}>✎ {tx("编辑", "Edit")}</button><small>{tx("也可以在项目 Chat 里直接告诉 Main Agent 怎么改这个任务。", "You can also tell Main Agent in the Project chat how to change this task.")}</small></div><p className="task-detail-description">{selectedExecutionTask.description || selectedExecutionTask.completion_criteria || tx("没有记录任务步骤详情。", "No task step details have been recorded.")}</p><TaskSpecView task={selectedExecutionTask} checks={executionOverview?.task_checks?.[selectedExecutionTask.id]} /><dl><dt>{tx("优先级", "Priority")}</dt><dd>{enumText(selectedExecutionTask.priority || "—")}</dd><dt>{tx("开始", "Start")}</dt><dd>{formatLocalTime(selectedExecutionTask.actual_start || selectedExecutionTask.planned_start)}</dd><dt>{tx("结束", "End")}</dt><dd>{formatLocalTime(selectedExecutionTask.actual_completion || (selectedExecutionTask.status === "completed" ? selectedExecutionTask.updated_at : null) || selectedExecutionTask.planned_due)}</dd></dl></>}{taskDetailTab === "jobs" && ((executionOverview?.recent_executions || []).filter(item => item.task_id === selectedExecutionTask.id).length ? (executionOverview.recent_executions.filter(item => item.task_id === selectedExecutionTask.id).map(item => <article className="task-detail-job" key={item.execution_id}><strong>{tx("尝试", "Attempt")} {item.attempt_number} · {enumText(item.execution_status)}</strong><small>{item.agent_id || tx("Agent 不可用", "Agent unavailable")} · {item.started_at ? formatLocalTime(item.started_at) : tx("开始时间未知", "Start unknown")} · {item.completed_at ? formatLocalTime(item.completed_at) : tx("未完成", "Not completed")}</small>{item.error_message && <p className="project-error-text">{item.error_message}</p>}{item.result_text && <p>{item.result_text}</p>}</article>)) : <p>{tx("这个任务没有执行作业记录。", "No Execution Jobs recorded for this Task.")}</p>)}{taskDetailTab === "qa" && <><div className="task-qa-summary"><strong>{tx("QA 状态", "QA Status")}</strong><span className={`status-pill status-${selectedExecutionTask.qa_status || "not_tested"}`}>{String(selectedExecutionTask.qa_status || "not_tested").replaceAll("_", " ")}</span><p>{tx("系统先按任务合同检查交付文件，QA 再审查方法和审查点。", "The system checks the files against the task contract first; QA then reviews the method and the review points.")}</p></div><TaskProgressNote progress={executionOverview?.task_checks?.[selectedExecutionTask.id]?.progress} /><TaskCheckResults checks={executionOverview?.task_checks?.[selectedExecutionTask.id]} />{((executionOverview?.qa_reviews || []).filter(item => item.task_id === selectedExecutionTask.id)).length ? (executionOverview.qa_reviews.filter(item => item.task_id === selectedExecutionTask.id).map(item => <article className="task-detail-job" key={item.id}><strong>{item.test_level} · {enumText(item.status)}{item.failure_kind ? <span className={`failure-kind failure-${item.failure_kind}`}>{failureKindLabel(item.failure_kind)}</span> : null}</strong><small>{item.reviewer_name || (item.reviewer_agent_id ? tx("没有 QA 审查人", "QA reviewer unavailable") : tx("系统", "System"))} · {formatLocalTime(item.created_at)}</small><p>{item.summary || tx("没有记录 QA 摘要。", "No QA summary recorded.")}</p>{(item.findings || []).map((finding, index) => <small key={index}>{finding}</small>)}</article>)) : <p>{tx("这个任务没有 QA 测试记录。", "No QA test records have been recorded for this Task.")}</p>}</>}{taskDetailTab === "results" && <><p>{selectedExecutionTask.completion_criteria || tx("未指定完成标准。", "Completion criteria not specified.")}</p>{(executionOverview?.recent_executions || []).filter(item => item.task_id === selectedExecutionTask.id).map(item => <article className="task-detail-job" key={item.execution_id}><strong>{enumText(item.review_status || item.execution_status)}</strong><p>{item.result_text || item.error_message || tx("没有记录结果文字。", "No result text recorded.")}</p>{item.review_comment && <small>{item.review_comment}</small>}</article>)}</>}</div></section></div>}
      {selectedTaskPlanVersion && <div className="task-plan-version-backdrop" role="presentation" onClick={() => setSelectedTaskPlanVersion(null)}><section className="task-plan-version-modal" role="dialog" aria-modal="true" aria-label={tx(`任务计划版本 ${selectedTaskPlanVersion.version}`, `Task Plan version ${selectedTaskPlanVersion.version}`)} onClick={event => event.stopPropagation()}><header><div><span>{tx("历史任务计划", "HISTORICAL TASK PLAN")}</span><h2>{tx("版本", "Version")} {selectedTaskPlanVersion.version}</h2><p>{enumText(selectedTaskPlanVersion.status)} · {formatLocalTime(selectedTaskPlanVersion.created_at, "")}</p></div><button className="icon-button" onClick={() => setSelectedTaskPlanVersion(null)} aria-label={tx("关闭", "Close")}>×</button></header><div className="task-plan-version-summary">{selectedTaskPlanVersion.change_summary || tx("没有修改摘要", "No change summary")}</div><div className="task-plan-version-content"><h3>{tx("任务（", "Tasks (")}{selectedTaskPlanVersion.snapshot?.tasks?.length || 0})</h3>{(selectedTaskPlanVersion.snapshot?.tasks || []).map((task, index) => <article className="task-plan-history-task" key={task.id || index}><div><strong>{task.name || tx("未命名任务", "Untitled task")}</strong><small>{task.description || task.completion_criteria || tx("没有记录描述", "No description recorded")}</small></div><span>{enumText(task.priority || "medium")}</span><span>{enumText(task.status || "not_started")}</span></article>)}<h3>{tx("依赖（", "Dependencies (")}{selectedTaskPlanVersion.snapshot?.dependencies?.length || 0})</h3>{(selectedTaskPlanVersion.snapshot?.dependencies || []).length ? (selectedTaskPlanVersion.snapshot.dependencies).map((edge, index) => { const tasks = selectedTaskPlanVersion.snapshot.tasks || []; const from = tasks.find(task => task.id === edge.task_id)?.name || edge.task_id; const to = tasks.find(task => task.id === edge.depends_on_task_id)?.name || edge.depends_on_task_id; return <div className="task-plan-history-dependency" key={edge.id || index}>{from} {tx("依赖于", "depends on")} {to}</div>; }) : <p className="task-plan-history-empty">{tx("这个版本没有依赖。", "No dependencies in this version.")}</p>}</div><footer><span>{tx("这是只读的历史快照，不会改动当前任务列表。", "This is a read-only historical snapshot. It does not change the active task list.")}</span><button className="secondary-action" onClick={() => setSelectedTaskPlanVersion(null)}>{tx("关闭", "Close")}</button></footer></section></div>}
      {workspaceTab === "prompt" && <section className="project-task-section project-prompt-section">
        <div className="section-title-row"><div><h2>{tx("项目提示词（P4）", "Project Prompt (P4)")}</h2><p>{tx("此文件由 Project ID 唯一关联，并由该项目内所有 Agent 共享。", "This file belongs to this Project ID and is shared by every Agent in the project.")}</p></div><span className={`status-pill ${projectPrompt?.status === "active" ? "status-done" : "status-pending"}`}>{enumText(projectPrompt?.status || tx("正在加载", "Loading"))}</span></div>
        {promptLoading ? <div className="project-empty compact">{tx("正在加载项目提示词…", "Loading Project Prompt…")}</div> : !projectPrompt ? <div className="project-empty compact"><p>{tx("此项目尚未初始化 Project Prompt。初始化只创建项目级 Prompt 草稿，不会调用模型。", "This project has no Project Prompt yet. Initialising creates a project-level draft only; no model is called.")}</p><button className="primary-action" onClick={initializeProjectPrompt}>{tx("初始化项目提示词", "Initialize Project Prompt")}</button></div> : <>
          <div className="project-prompt-meta">{tx("项目 ID：", "Project ID:")} {selectedProjectId} {tx("· 候选版本：", "· Candidate version:")} {projectPrompt?.version || 0} {tx("· 生效版本：", "· Active version:")} {projectPrompt?.active_version || tx("无", "None")} {tx("· 状态：", "· Status:")} {enumText(projectPrompt?.status || "missing")}</div>
          <div className="project-prompt-history project-prompt-history-list"><strong>{tx("版本历史", "Version history")}</strong><p className="project-prompt-history-hint">{tx("选择版本查看内容；编辑并保存会创建一个新的候选版本，不会改写历史版本。", "Pick a version to view it. Editing and saving creates a new candidate version; older versions are never changed.")}</p>{promptVersions.map(item => <button type="button" className={`project-prompt-version-row ${Number(item.version) === Number(projectPrompt?.active_version) ? "is-active-version" : ""}`} key={item.version} onClick={() => openPromptVersion(item.version)}><span className="project-prompt-version-name">v{item.version} · {enumText(item.status)}{Number(item.version) === Number(projectPrompt?.active_version) ? tx("· 当前 P4", "· CURRENT P4") : ""}</span><small>{item.change_summary || "—"}</small><span className="project-prompt-version-open">{tx("查看 / 编辑 →", "View / Edit →")}</span></button>)}</div>
          <div className="project-prompt-policy-note">{tx("Agent 使用", "Agents use the")} <strong>{tx("生效的 P4 版本", "Active P4 version")}</strong>{tx("。较新的候选版本在负责人批准前不会替换生效的提示词。如果从未有版本生效，会使用标为草稿的初始候选基线。", ". A newer pending candidate does not replace the active prompt until Product Owner approval. If no version has ever been activated, the initial pending baseline is supplied with an explicit draft status.")}</div>
        </>}
      </section>}
      {selectedPromptVersion && <div className="task-plan-version-backdrop prompt-version-backdrop" role="presentation" onClick={() => setSelectedPromptVersion(null)}><section className="task-plan-version-modal prompt-version-modal" role="dialog" aria-modal="true" aria-label={tx(`项目提示词版本 ${selectedPromptVersion.version}`, `Project Prompt version ${selectedPromptVersion.version}`)} onClick={event => event.stopPropagation()}><header><div><span>{tx("项目提示词 · P4", "PROJECT PROMPT · P4")}</span><h2>{tx("版本", "Version")} {selectedPromptVersion.version}</h2><p>{enumText(selectedPromptVersion.status)} · {formatLocalTime(selectedPromptVersion.created_at, "")}</p></div><button className="icon-button" onClick={() => setSelectedPromptVersion(null)} aria-label={tx("关闭", "Close")}>×</button></header><div className="prompt-version-modal-meta">{selectedPromptVersion.change_summary || tx("项目提示词版本内容", "Project Prompt version content")} <span>{Number(selectedPromptVersion.version) === Number(projectPrompt?.active_version) ? tx("生效版本", "Active version") : Number(selectedPromptVersion.version) === Number(projectPrompt?.version) ? tx("当前候选", "Current candidate") : tx("历史版本", "Historical version")}</span></div><div className="prompt-version-modal-editor">{promptModalLoading ? <div className="project-empty">{tx("正在加载版本…", "Loading version…")}</div> : <textarea value={promptModalContent} onChange={event => setPromptModalContent(event.target.value)} spellCheck={false} />}</div><footer><span>{tx("保存会生成一个新的候选版本，已有版本不会被修改。", "Saving creates a new candidate version. Existing versions remain immutable.")}</span><div className="prompt-version-modal-actions"><button className="secondary-action" onClick={() => setSelectedPromptVersion(null)}>{tx("关闭", "Close")}</button><button className="secondary-action" onClick={savePromptModalVersion} disabled={promptModalLoading || promptModalSaving || !promptModalContent.trim()}>{promptModalSaving ? tx("正在保存…", "Saving…") : tx("保存为新版本", "Save as New Version")}</button>{Number(selectedPromptVersion.version) !== Number(projectPrompt?.active_version) && <button className="primary-action" onClick={() => activateProjectPrompt(selectedPromptVersion.version)} disabled={promptModalLoading || promptModalSaving || !promptModalContent.trim()}>{Number(selectedPromptVersion.version) === Number(projectPrompt?.version) && selectedPromptVersion.status === "pending_review" ? tx("批准并生效", "Approve & Activate") : tx("设为生效的 P4", "Set as Active P4")}</button>}</div></footer></section></div>}
      {workspaceTab === "knowledge" && <section className="project-task-section project-knowledge-section">
        <div className="section-title-row"><div><h2>{tx("项目知识", "Project Knowledge")}</h2><p>{tx("项目级持久知识，与 P4 指令和单个 Chat 历史分离。", "Durable project knowledge, kept apart from the P4 instructions and from individual chat histories.")}</p></div><span className="status-pill status-done">{projectKnowledge.filter(item => item.status === "active").length} {tx("条生效 ·", "active ·")} {projectKnowledge.filter(item => item.status === "proposed").length} {tx("待确认", "proposed")}</span></div>
        <div className="project-knowledge-form"><select value={knowledgeType} onChange={event => setKnowledgeType(event.target.value)}><option value="business">{tx("业务", "Business")}</option><option value="technical">{tx("技术", "Technical")}</option><option value="data">{tx("数据", "Data")}</option><option value="decision">{tx("决策", "Decision")}</option><option value="process">{tx("流程", "Process")}</option><option value="other">{tx("其他", "Other")}</option></select><input value={knowledgeTitle} onChange={event => setKnowledgeTitle(event.target.value)} placeholder={tx("知识标题", "Knowledge title")}/><textarea value={knowledgeContent} onChange={event => setKnowledgeContent(event.target.value)} placeholder={tx("记录已确认的项目知识、理由、数据特征或业务规则…", "Record confirmed project knowledge, rationale, data characteristics or business rules…")} rows={3}/><div className="page-actions"><button className="primary-action" onClick={addProjectKnowledge} disabled={!knowledgeTitle.trim() || !knowledgeContent.trim()}>{tx("添加知识", "Add Knowledge")}</button></div></div>
        {projectKnowledge.map(item => <article className="project-knowledge-item" key={item.id}><div><strong>{item.title}</strong><span className="status-pill">{item.knowledge_type}</span><span className={`status-pill ${item.status === "active" ? "status-done" : "status-pending"}`}>{enumText(item.status)}</span></div><p>{item.content}</p><small>{item.source_chat_id ? tx(`来源对话：${item.source_chat_id}`, `Source Chat: ${item.source_chat_id}`) : tx("手动记录", "Manually recorded")} {tx("· 更新于", "· Updated")} {formatLocalTime(item.updated_at, "")}</small>{item.status === "proposed" && <button className="secondary-action" onClick={() => approveProjectKnowledge(item.id)}>{tx("确认知识", "Confirm Knowledge")}</button>}<button className="secondary-action" onClick={() => archiveProjectKnowledge(item.id)}>{tx("归档", "Archive")}</button></article>)}
        {!projectKnowledge.length && <div className="project-empty compact">{tx("没有记录项目知识。", "No Project Knowledge recorded.")}</div>}
      </section>}
    </>}
  </div>;

  return <div className="dashboard-page"><div className="page-heading"><div><div className="eyebrow">{tx("项目管理", "PROJECT MANAGEMENT")}</div><h1>{tx("项目", "Projects")}</h1><p>{tx("查询已正式立项的项目，并查看项目计划、任务和执行情况。", "Browse approved projects and their plans, tasks and execution.")}</p></div><button className="secondary-action" onClick={loadProjects} disabled={loading}>{tx("↻ 刷新", "↻ Refresh")}</button></div>
    <section className="project-search-panel"><div className="project-search-controls"><label className="project-search-input"><span>⌕</span><input value={search} onChange={e => setSearch(e.target.value)} placeholder={tx("按名称或目标搜索项目…", "Search projects by name or objective…")} /></label><select value={statusFilter} onChange={e => setStatusFilter(e.target.value)} aria-label={tx("按状态筛选项目", "Filter projects by status")}><option value="all">{tx("全部状态", "All statuses")}</option><option value="New">{tx("新建", "New")}</option><option value="Pending Approval">{tx("待批准", "Pending Approval")}</option><option value="Ready to Start">{tx("可以开始", "Ready to Start")}</option><option value="Executing">{tx("执行中", "Executing")}</option><option value="Paused">{tx("已暂停", "Paused")}</option><option value="Blocked">{tx("受阻", "Blocked")}</option><option value="Failed">{tx("失败", "Failed")}</option><option value="Completed">{tx("已完成", "Completed")}</option><option value="Archived">{tx("已归档", "Archived")}</option></select></div>
      <div className="project-list-summary"><span>{filtered.length} {tx("个项目", "project(s)")}</span><span>{tx("这里只列出已批准、正式创建的项目。", "Only approved, formally created projects are listed here.")}</span></div>
      {error && <div className="project-error">{error}</div>}
      {loading ? <div className="project-empty">{tx("正在加载项目…", "Loading projects…")}</div> : filtered.length ? <div className="project-list">{filtered.map(project => <button className="project-list-item" key={project.id} onClick={() => openProject(project.id)}><div className="project-list-main"><div className="project-list-title"><strong>{project.name}</strong><span className={`status-pill ${projectStatusClass(projectDisplayStatus(project))}`}>{statusText(projectDisplayStatus(project))}</span></div><p className="project-list-objective" title={project.objective || project.description || ""}>{project.objective || project.description || tx("没有记录项目目标。", "No project objective recorded.")}</p><div className="project-list-meta"><span>{tx("优先级：", "Priority:")} <b>{enumText(project.priority || "—")}</b></span><span>{tx("任务：", "Tasks:")} <b>{project.completed_task_count || 0}/{project.task_count || 0}</b></span><span>{tx("团队：", "Team:")} <b>{project.team_count || 0}</b></span><span>{tx("对话：", "Chats:")} <b>{project.chat_count || 0}</b></span><span>{tx("更新于：", "Updated:")} <b>{formatLocalDate(project.updated_at)}</b></span></div></div><span className="project-open-indicator">{tx("查看详情 →", "View details →")}</span></button>)}</div> : <div className="project-empty"><div className="project-empty-icon">▤</div><strong>{projects.length ? tx("没有匹配的项目", "No matching projects") : tx("还没有项目", "No projects yet")}</strong><p>{projects.length ? tx("试试换个搜索词或状态筛选。", "Try changing the search term or status filter.") : tx("Main Agent 创建并获批的项目会显示在这里。先在“对话”里讨论项目提案。", "Approved projects created by Main Agent will appear here. Start in Chat & Inquiry to discuss a project proposal.")}</p></div>}
    </section>
  </div>;
}

function WorkspacePage({ files, workspace, renderTree, onUpload, onCreateFolder }) {
  return <div className="standard-page"><div className="page-heading"><div><div className="eyebrow">{tx("本地文件", "LOCAL FILES")}</div><h1>{tx("工作区", "Workspace")}</h1><p>{tx("管理本地工作区文件和项目交付物。", "Manage local workspace files and project deliverables.")}</p></div><div className="page-actions"><button className="secondary-action" onClick={onCreateFolder}>{tx("＋ 新建文件夹", "＋ New Folder")}</button><button className="primary-action" onClick={onUpload}>{tx("↑ 上传文件", "↑ Upload Files")}</button></div></div><section className="simple-panel workspace-page-panel"><div className="workspace-location">▰ {workspace}</div><div className="workspace-page-tree">{files.length ? renderTree(files) : <div className="workspace-empty">{tx("工作区是空的", "Workspace is empty")}</div>}</div></section></div>;
}


const LANGUAGE_CARD_TEXT = {
  zh: { title: "语言", intro: "界面文字、对话里的系统消息、卡片按钮和模型输出（回答、任务名、QA 说明）使用的语言。切换后只影响新内容，已有的对话和任务不会改写。文件名、代码、报错原文和数据不翻译。",
        system: "跟随系统", detected: (name) => `当前系统语言：${name}`, unknown: "还没检测到系统语言，暂按英文", saved: (name) => `已保存。新的回答和系统消息会使用${name}。`, failed: "保存失败：" },
  en: { title: "Language", intro: "The language of the interface text, of system messages and card buttons in chats, and of model output (answers, task names, QA notes). A change applies to new content only; existing chats and tasks are not rewritten. File names, code, quoted errors and data are never translated.",
        system: "Follow system", detected: (name) => `System language: ${name}`, unknown: "No system language detected yet; English is used", saved: (name) => `Saved. New answers and system messages will use ${name}.`, failed: "Could not save: " },
};
const LANGUAGE_NAMES = { "zh-CN": "简体中文", en: "English" };

function LanguageSettingsCard() {
  const [settings, setSettings] = useState(null);
  const [notice, setNotice] = useState("");
  const [failure, setFailure] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => { request("/ui-settings").then(setSettings).catch(err => setFailure(err.message)); }, []);
  const text = LANGUAGE_CARD_TEXT[settings?.effective_language === "zh-CN" ? "zh" : "en"];
  async function choose(language) {
    setSaving(true); setNotice(""); setFailure("");
    try {
      const updated = await request("/ui-settings", { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ language }) });
      setSettings(updated);
      const nextText = LANGUAGE_CARD_TEXT[updated.effective_language === "zh-CN" ? "zh" : "en"];
      setUiLanguage(updated.effective_language);
      setNotice(nextText.saved(LANGUAGE_NAMES[updated.effective_language] || updated.effective_language));
    } catch (err) {
      setFailure(text.failed + err.message);
    } finally {
      setSaving(false);
    }
  }
  return <section className="settings-card"><h2>{text.title}</h2><p>{text.intro}</p>
    {settings ? <>
      <label className="settings-field">{text.title}<select value={settings.language} disabled={saving} onChange={event => choose(event.target.value)}>
        <option value="system">{text.system}{settings.system_language ? ` (${LANGUAGE_NAMES[settings.system_language] || settings.system_language})` : ""}</option>
        <option value="zh-CN">简体中文</option>
        <option value="en">English</option>
      </select></label>
      {settings.language === "system" && <div className="settings-info">{settings.system_language ? text.detected(LANGUAGE_NAMES[settings.system_language] || settings.system_language) : text.unknown}</div>}
    </> : !failure && <div className="settings-info">…</div>}
    {notice && <div className="settings-success">{notice}</div>}
    {failure && <div className="error-banner">{failure}</div>}
  </section>;
}

const ZONE_TEXT = {
  zh: { title: "时区与位置", intro: "时间按这个时区显示，Main Agent 回答「现在几点、今天几号」也按它。默认跟随电脑。位置可以不填：只在问天气、本地资讯这类和地点有关的问题时使用，系统不会自动定位。",
        zone: "时区", system: "跟随系统", location: "所在城市（可选）", placeholder: "例如：Auckland, New Zealand", save: "保存", savedZone: (zone) => `已保存（时区：${zone}）。刷新页面后所有时间按这个时区显示。`, failed: "保存失败：" },
  en: { title: "Time zone and location", intro: "Times are shown in this time zone, and the Main Agent uses it for \"what time / what day is it\". It follows the computer by default. Location is optional: it is only used for place-dependent questions such as weather or local news, and is never detected automatically.",
        zone: "Time zone", system: "Follow system", location: "City (optional)", placeholder: "e.g. Auckland, New Zealand", save: "Save", savedZone: (zone) => `Saved (time zone: ${zone}). Reload the page to show every time in it.`, failed: "Could not save: " },
};

function TimeZoneLocationCard() {
  const [settings, setSettings] = useState(null);
  const [zone, setZone] = useState("system");
  const [location, setLocation] = useState("");
  const [notice, setNotice] = useState("");
  const [failure, setFailure] = useState("");
  const [saving, setSaving] = useState(false);
  const zones = useMemo(() => { try { return Intl.supportedValuesOf("timeZone"); } catch { return []; } }, []);
  useEffect(() => { request("/ui-settings").then(data => { setSettings(data); setZone(data.timezone || "system"); setLocation(data.location || ""); }).catch(err => setFailure(err.message)); }, []);
  const text = ZONE_TEXT[uiIsZh() ? "zh" : "en"];
  async function save() {
    setSaving(true); setNotice(""); setFailure("");
    try {
      const updated = await request("/ui-settings", { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ timezone: zone, location }) });
      setSettings(updated); setDisplayTimeZone(updated.effective_timezone);
      setNotice(text.savedZone(updated.effective_timezone || "—"));
    } catch (err) {
      setFailure(text.failed + err.message);
    } finally {
      setSaving(false);
    }
  }
  return <section className="settings-card"><h2>{text.title}</h2><p>{text.intro}</p>
    {settings && <div className="context-settings-grid">
      <label className="settings-field">{text.zone}<select value={zone} disabled={saving} onChange={event => setZone(event.target.value)}>
        <option value="system">{text.system}{settings.system_timezone ? ` (${settings.system_timezone})` : ""}</option>
        {zones.map(item => <option key={item} value={item}>{item}</option>)}
      </select></label>
      <label className="settings-field">{text.location}<input value={location} maxLength={120} placeholder={text.placeholder} onChange={event => setLocation(event.target.value)} /></label>
      <div><button className="primary-action" disabled={saving} onClick={save}>{text.save}</button></div>
    </div>}
    {notice && <div className="settings-success">{notice}</div>}
    {failure && <div className="error-banner">{failure}</div>}
  </section>;
}

const QA_DISPUTE_TEXT = {
  zh: { title: "QA 分歧", intro: "Specialist 认为 QA 的意见有误并给出依据时，由谁先裁决。能用代码算出的数字（行数、合计、最大项）由系统直接给出，不在分歧范围内。",
        main_agent: "先由 Main Agent 裁决（判断不了或同一任务再有分歧时问我）", ask_me: "都问我", saved: "已保存。", failed: "保存失败：" },
  en: { title: "QA disagreements", intro: "Who rules first when a Specialist objects to a QA finding with evidence. Numbers the code can compute (row counts, totals, the largest group) come from the system and are not disputed.",
        main_agent: "The Main Agent rules first (asks me when it cannot decide or the task is disputed again)", ask_me: "Always ask me", saved: "Saved.", failed: "Could not save: " },
};

function QaDisputeSettingsCard() {
  const [settings, setSettings] = useState(null);
  const [notice, setNotice] = useState("");
  const [failure, setFailure] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => { request("/ui-settings").then(setSettings).catch(err => setFailure(err.message)); }, []);
  const text = QA_DISPUTE_TEXT[uiIsZh() ? "zh" : "en"];
  async function choose(mode) {
    setSaving(true); setNotice(""); setFailure("");
    try {
      setSettings(await request("/ui-settings", { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ qa_dispute_mode: mode }) }));
      setNotice(text.saved);
    } catch (err) {
      setFailure(text.failed + err.message);
    } finally {
      setSaving(false);
    }
  }
  return <section className="settings-card"><h2>{text.title}</h2><p>{text.intro}</p>
    {settings && <label className="settings-field">{text.title}<select value={settings.qa_dispute_mode || "main_agent"} disabled={saving} onChange={event => choose(event.target.value)}>
      <option value="main_agent">{text.main_agent}</option>
      <option value="ask_me">{text.ask_me}</option>
    </select></label>}
    {notice && <div className="settings-success">{notice}</div>}
    {failure && <div className="error-banner">{failure}</div>}
  </section>;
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
        setNotice(tx("配置已保存，Ollama 运行参数已验证。", "Configuration saved. Ollama runtime parameters verified."));
      } else if (data.runtime?.status === "verification_mismatch") {
        setNotice(tx("配置已保存，但实际运行上下文与目标不一致。", "Configuration saved, but actual runtime context does not match the target."));
      } else if (data.runtime?.status === "reload_failed") {
        setNotice(tx("配置已保存，但模型重新加载失败。", "Configuration saved, but model reload failed."));
      } else {
        setNotice(tx("配置已保存，运行参数待验证。", "Configuration saved; runtime verification is pending."));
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
    <div className="page-heading"><div><div className="eyebrow">{tx("配置", "CONFIGURATION")}</div><h1>{tx("设置", "Settings")}</h1><p>{tx("管理本地模型、Token 上下文预算、项目访问权限和系统连接。", "Manage local models, the token context budget, project access and system connections.")}</p></div></div>
    <section className="settings-card">
      <div className="section-title-row"><div><h2>{tx("已安装的模型", "Installed Models")}</h2><p>{tx("本机已安装的 Ollama 模型。点击模型查看和配置独立运行参数。", "Ollama models installed on this computer. Click a model to view and set its own runtime settings.")}</p></div><button className="secondary-action" onClick={onRefreshModels} disabled={modelsLoading}>{modelsLoading ? tx("正在刷新…", "Refreshing…") : tx("刷新模型", "Refresh models")}</button></div>
      <div className="model-inventory-list">
        {models.map(item => <button type="button" className="model-inventory-row model-inventory-button" key={item} onClick={() => openModelConfig(item)} aria-label={tx(`配置 ${item}`, `Configure ${item}`)}>
          <span className="model-inventory-dot"/><strong>{item}</strong><span className="model-inventory-status">{tx("已安装", "Installed")}</span><span className="model-inventory-chevron">›</span>
        </button>)}
        {!models.length && <div className="settings-info">{modelsLoading ? tx("正在加载已安装的 Ollama 模型…", "Loading installed Ollama models…") : tx("没有检测到本地模型。", "No local models detected.")}</div>}
      </div>
      {modelsError && <div className="error-banner">{modelsError}</div>}
      <div className="settings-info">{models.length} {tx("个本地模型", "local model(s) detected")}</div>
    </section>

    {selectedModel && <div className="runtime-modal-backdrop" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget && !saving) setSelectedModel(""); }}>
      <section className="runtime-modal" role="dialog" aria-modal="true" aria-labelledby="runtime-modal-title">
        <div className="runtime-modal-header">
          <div><h2 id="runtime-modal-title">{tx("模型与上下文", "Model & Context")}</h2><p>{tx("模型运行配置", "Model Runtime Configuration")}</p></div>
          <button type="button" className="runtime-modal-close" onClick={() => setSelectedModel("")} disabled={saving} aria-label={tx("关闭", "Close")}>×</button>
        </div>
        {loadingRuntime ? <div className="settings-info">{tx("正在加载", "Loading")} {selectedModel} {tx("配置…", "configuration…")}</div> : draft ? <form onSubmit={saveRuntime} className="context-settings-grid runtime-modal-form">
          <div className="runtime-model-name"><span>{tx("模型名称", "Model Name")}</span><strong>{selectedModel}</strong><small>{tx("该配置仅应用于此模型，不影响其他模型或 Agent 分配。", "These settings apply to this model only; other models and Agent assignments are not affected.")}</small></div>
          <label className="settings-field">{tx("目标运行上下文", "Target Runtime Context")}<input type="number" min="2048" max="262144" step="1024" value={draft.num_ctx} onChange={e => update("num_ctx", e.target.value)}/></label>
          <label className="settings-field">{tx("应用 Token 额度", "Application Token Budget")}<input type="number" min="1024" step="256" value={draft.application_budget_tokens} onChange={e => update("application_budget_tokens", e.target.value)}/></label>
          <label className="settings-field">{tx("输出 Token 预留", "Output Token Reserve")}<input type="number" min="0" step="256" value={draft.output_reserve_tokens} onChange={e => update("output_reserve_tokens", e.target.value)}/></label>
          <label className="settings-field">{tx("警告阈值（%）", "Warning Threshold (%)")}<input type="number" min="51" max="95" value={draft.warning_threshold_percent} onChange={e => update("warning_threshold_percent", e.target.value)}/></label>
          <label className="settings-field">{tx("恢复阈值（%）", "Recovery Threshold (%)")}<input type="number" min="50" max="94" value={draft.recovery_threshold_percent} onChange={e => update("recovery_threshold_percent", e.target.value)}/></label>
          <label className="settings-field">{tx("保持加载时间", "Keep Alive")}<input value={draft.keep_alive || "10m"} onChange={e => update("keep_alive", e.target.value)} placeholder="10m"/><small>{tx("例如 10m、5m 或 0（按 Ollama 支持的格式）。", "For example 10m, 5m or 0 (any format Ollama accepts).")}</small></label>
          <div className="runtime-status-panel">
            <h3>{tx("运行状态", "Runtime Status")}</h3>
            <div className="runtime-status-grid">
              <div><span>{tx("目标上下文", "Target Context")}</span><strong>{targetContext ? targetContext.toLocaleString() : "—"}</strong></div>
              <div><span>{tx("实际运行上下文", "Actual Runtime Context")}</span><strong>{actualContext ? actualContext.toLocaleString() : runtimeStatus?.status_source === "model_not_loaded" ? tx("未加载", "Not loaded") : tx("未验证", "Not verified")}</strong></div>
              <div><span>{tx("运行状态", "Runtime State")}</span><strong className={runtimeTone}>{statusText(runtimeLabel)}</strong></div>
              <div><span>{tx("分配的 Agent", "Assigned Agents")}</span><strong>{tx("在 Agent 管理中设置", "Managed in Agent Management")}</strong></div>
            </div>
            <small>{tx("实际运行状态来自 Ollama /api/ps。保存后会按此模型的配置重新加载并验证。", "The live status comes from Ollama /api/ps. After saving, the model is reloaded with these settings and checked.")}</small>
          </div>
          {notice && <div className={contextMismatch ? "error-banner" : "settings-success"}>{notice}</div>}
          {error && <div className="error-banner">{error}</div>}
          <div className="context-settings-actions"><button type="button" className="secondary-action" onClick={() => setSelectedModel("")} disabled={saving}>{tx("取消", "Cancel")}</button><button className="primary-action" type="submit" disabled={saving}>{saving ? tx("正在保存并应用…", "Saving & Applying…") : tx("保存并应用", "Save & Apply")}</button></div>
        </form> : <div className="error-banner">{error || tx("无法加载这个模型的运行配置。", "Could not load this model's runtime configuration.")}</div>}
      </section>
    </div>}

    <LanguageSettingsCard />
    <QaDisputeSettingsCard />
    <TimeZoneLocationCard />
    <section className="settings-card"><h2>{tx("项目访问", "Project Access")}</h2><p>{tx("限制现有聊天文件工具可访问的项目目录。", "Limits which project folder the chat file tools can reach.")}</p>{projectSettings ? <><label className="settings-field">{tx("项目根目录", "Project root")}<input value={projectPathDraft} onChange={event => setProjectPathDraft(event.target.value)} /></label><button className="primary-action" onClick={() => updateProjectSettings({ project_root: projectPathDraft })}>{tx("保存项目路径", "Save project path")}</button><label className="settings-checkbox"><input type="checkbox" checked={projectSettings.read_enabled} onChange={event => updateProjectSettings({ read_enabled: event.target.checked })}/> {tx("允许读取项目文件", "Allow reading project files")}</label><label className="settings-checkbox"><input type="checkbox" checked={projectSettings.write_enabled} disabled={!projectSettings.read_enabled} onChange={event => updateProjectSettings({ write_enabled: event.target.checked })}/> {tx("允许修改项目文件", "Allow modifying project files")}</label></> : <div className="settings-info">{tx("项目访问设置不可用。", "Project access settings unavailable.")}</div>}</section>
    <section className="settings-card"><h2>{tx("服务", "Services")}</h2><div className="service-line"><span>Ollama</span><span className="status-pill status-done">{tx("本地服务", "Local service")}</span></div><div className="service-line"><span>{tx("网络搜索", "Web search")}</span><span className={`status-pill ${searchReady ? "status-done" : "status-pending"}`}>{searchReady ? tx("已配置", "Configured") : tx("未配置", "Not configured")}</span></div></section>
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
      setMainAgent(data.main_agent); setNotice(tx("Main Agent 模型已更新。", "Main Agent model updated."));
    } catch (err) { setError(err.message); }
    finally { setSaving(false); }
  }
  async function saveAgent(event) {
    event.preventDefault(); setSaving(true); setError(""); setNotice("");
    try {
      if (!models.includes(draft.model)) throw new Error(tx("请选择一个已安装的 Ollama 模型。", "Please select an installed Ollama model."));
      const path = editing.mode === "create" ? "/agents" : `/agents/${editing.agentId}`;
      const method = editing.mode === "create" ? "POST" : "PUT";
      const data = await request(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(draft) });
      setNotice(editing.mode === "create" ? tx("Specialist Agent 已创建。", "Specialist Agent created.") : tx("Agent 已更新。", "Agent updated."));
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
      ? tx(`删除自定义 Agent“${agent.display_name}”？它的自定义配置会被移除。`, `Delete custom Agent “${agent.display_name}”? Its custom configuration will be removed.`)
      : tx(`永久删除预置 Agent“${agent.display_name}”及其 Markdown 角色文件？此操作无法撤销。`, `Permanently delete predefined Agent “${agent.display_name}” and its Markdown role file? This cannot be undone.`);
    if (!window.confirm(warning)) return;
    try { await request(`/agents/${agent.agent_id}`, { method: "DELETE" }); setNotice(tx("Agent 已永久删除。", "Agent permanently deleted.")); await load(); }
    catch (err) { setError(err.message); }
  }
  const grouped = agents.reduce((acc, agent) => {
    const category = agent.is_custom ? (agent.category || "Other") : (agent.category || (agent.agent_id === "sql_agent" || agent.agent_id === "data_analyst" ? "Data & Analytics" : agent.agent_id === "developer" ? "Development" : agent.agent_id === "qa_agent" ? "Quality Assurance" : "Research"));
    (acc[category] ||= []).push(agent); return acc;
  }, {});
  const inheritedToolNames = [...new Set(capabilityCatalog.filter(item => (draft.capabilities || []).includes(item.capability_id)).flatMap(item => item.grants_tools || []))];
  const effectiveAdditionalTools = [...new Set([...inheritedToolNames, ...(draft.allowed_tools || [])])].filter(name => !(draft.denied_tools || []).includes(name));

  return <div className="standard-page">
    <div className="page-heading"><div><div className="eyebrow">{tx("团队配置", "TEAM CONFIGURATION")}</div><h1>{tx("Agent 管理", "Agent Management")}</h1><p>{tx("管理 Main Agent 和 Specialist Agents。Main Agent 负责规划与调度，Specialist 由 Main Agent 按任务动态选择。", "Manage the Main Agent and Specialist Agents. The Main Agent plans and dispatches; it picks Specialists task by task.")}</p></div><div className="page-actions"><button className="secondary-action" onClick={onRefreshModels} disabled={modelsLoading}>{modelsLoading ? tx("正在加载模型…", "Loading models…") : tx("刷新模型", "Refresh models")}</button><button className="primary-action" onClick={startNew}>{tx("＋ 添加 Specialist", "＋ Add Specialist")}</button></div></div>
    <section className="settings-card agent-main-card">
      <div className="service-line"><div><h2 style={{ margin: 0 }}>Main Agent</h2><small>{tx("系统内置 · 团队负责人 · 不能删除", "System-defined · Team Lead · Cannot be deleted")}</small></div><span className="status-pill status-done">{tx("核心 Agent", "Core Agent")}</span></div>
      <p>{tx("Main Agent 是系统预定义的核心 Agent，负责理解用户需求、规划任务、选择 Specialist、调用工具和审核结果。", "The Main Agent is the built-in core Agent. It understands requests, plans tasks, picks Specialists, calls tools and reviews results.")}</p>
      <div className="agent-main-model"><label className="settings-field">{tx("执行模型", "Execution Model")}<select value={mainDraft} onChange={e => setMainDraft(e.target.value)}><option value="" disabled>{tx("选择已安装的模型", "Select installed model")}</option>{mainDraft && !models.includes(mainDraft) && <option value={mainDraft} disabled>{mainDraft} {tx("（未安装）", "(not installed)")}</option>}{models.map(model => <option key={model} value={model}>{model}</option>)}</select></label><button className="primary-action" disabled={saving || !mainDraft || mainDraft === mainAgent.model} onClick={saveMainModel}>{saving ? tx("正在保存…", "Saving…") : tx("保存模型", "Save Model")}</button></div>
      <div className="settings-info">{tx("当前模型：", "Current model:")} {mainAgent.model || tx("未配置", "Not configured")}{tx("。Main Agent 的模型与 Specialist 的模型分配相互独立。", ". The Main Agent model is independent of Specialist model assignments.")}</div>{modelsError && <div className="error-banner">{modelsError}</div>}
    </section>

    <section className="settings-card">
      <div className="service-line"><div><h2 style={{ margin: 0 }}>{tx("Specialist Agent", "Specialist Agents")}</h2><small>{tx("预置和自定义的 Specialist 角色", "Predefined and custom specialist roles")}</small></div><span className="status-pill">{agents.length} {tx("Agent", "Agents")}</span></div>
      {loading ? <div className="settings-info">{tx("正在加载 Agent…", "Loading agents…")}</div> : agents.length ? Object.entries(grouped).map(([category, items]) => <div className="agent-category-group" key={category}>
        <div className="agent-category-heading">{agentCategoryText(category)} <span>{items.length}</span></div>
        {items.map(agent => <div className="agent-list-row" key={agent.agent_id}>
          <div className="agent-list-main"><strong>{agent.display_name}</strong><small>{agent.description || (agent.capabilities || []).slice(0, 3).map(id => { const cap = capabilityCatalog.find(item => item.capability_id === id); return cap ? tx(cap.name_zh || cap.name, cap.name) : id; }).join(" · ") || tx("Specialist 角色", "Specialist role")}</small><small>{agent.model || tx("未配置模型", "Model not configured")} · {agent.is_custom ? tx("自定义 Agent", "Custom Agent") : tx("预置 Agent", "Predefined Agent")}</small></div>
          <span className={`status-pill ${agent.enabled ? "status-done" : "status-pending"}`}>{agent.enabled ? tx("已启用", "Enabled") : tx("已停用", "Disabled")}</span>
          <button className="secondary-action" onClick={() => startEdit(agent)}>{tx("编辑", "Edit")}</button>
          <button className="secondary-action" onClick={() => toggleAgent(agent)}>{agent.enabled ? tx("停用", "Disable") : tx("启用", "Enable")}</button>
          <button className="secondary-action danger-action" onClick={() => deleteAgent(agent)}>{tx("删除", "Delete")}</button>
        </div>)}
      </div>) : <div className="settings-info">{tx("没有注册的 Specialist Agent。", "No Specialist Agents registered.")}</div>}
    </section>


    {editing && <div className="runtime-modal-backdrop agent-modal-backdrop" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget && !saving) closeEditor(); }}>
      <section className="runtime-modal agent-editor-modal" role="dialog" aria-modal="true" aria-labelledby="agent-editor-title">
        <div className="runtime-modal-header agent-editor-header"><div><div className="eyebrow">{tx("Specialist 配置", "SPECIALIST CONFIGURATION")}</div><h2 id="agent-editor-title">{editing.mode === "create" ? tx("添加 Specialist Agent", "Add Specialist Agent") : tx(`编辑 ${draft.display_name}`, `Edit ${draft.display_name}`)}</h2><p>{editing.mode === "create" ? tx("配置 Agent 的身份、运行方式、能力和权限。", "Configure the Agent identity, runtime, capabilities and permissions.") : editing.isCustom ? tx("更新这个 Specialist Agent 的配置。", "Update this Specialist Agent's configuration.") : tx("预置 Agent · 身份受保护", "Predefined Agent · Identity is protected")}</p></div><button type="button" className="runtime-modal-close" onClick={closeEditor} disabled={saving} aria-label={tx("关闭", "Close")}>×</button></div>
        <form onSubmit={saveAgent} className="tool-editor-grid agent-modal-form">
          <label className="settings-field">{tx("Agent 名称 *", "Agent name *")}<input required maxLength={80} value={draft.display_name} onChange={e => setDraft({ ...draft, display_name: e.target.value })} placeholder={tx("例如：文档分析员", "e.g. Document Analyst")} /></label>
          <label className="settings-field">{tx("类别", "Category")}<select value={draft.category} onChange={e => setDraft({ ...draft, category: e.target.value })}>{categories.map(category => <option key={category} value={category}>{agentCategoryText(category)}</option>)}</select></label>
          <label className="settings-field tool-field-wide">{tx("描述", "Description")}<textarea rows={2} maxLength={500} value={draft.description} onChange={e => setDraft({ ...draft, description: e.target.value })} placeholder={tx("这个 Agent 负责哪些工作？", "What responsibilities does this Agent handle?")} /></label>
          <label className="settings-field">{tx("执行模型 *", "Execution model *")}<select required value={draft.model} onChange={e => setDraft({ ...draft, model: e.target.value })}><option value="" disabled>{tx("选择已安装的模型", "Select installed model")}</option>{models.map(model => <option key={model} value={model}>{model}</option>)}</select></label>
          <label className="settings-field">{tx("状态", "Status")}<select value={draft.enabled ? "enabled" : "disabled"} onChange={e => setDraft({ ...draft, enabled: e.target.value === "enabled" })}><option value="enabled">{tx("已启用", "Enabled")}</option><option value="disabled">{tx("已停用", "Disabled")}</option></select></label>
          <section className="agent-form-section tool-field-wide"><div className="agent-section-heading"><div><h3>{tx("分配的能力", "Assigned Capabilities")}</h3><p>{tx("选择 Agent 可以承担的业务工作。Capability 会自动继承对应 Tools；未实现的能力不可分配。", "Pick the work this Agent can take on. A Capability brings its Tools with it; unimplemented Capabilities cannot be assigned.")}</p></div><span className="agent-selection-count">{(draft.capabilities || []).length} {tx("已选", "selected")}</span></div><AgentCapabilityAssignments catalog={capabilityCatalog} agent={draft} onChange={capabilities => setDraft({ ...draft, capabilities })} /></section>
          <label className="settings-field tool-field-wide">{tx("其他技能描述", "Additional descriptive skills")} <small>{tx("仅用于 Main Agent 匹配任务，不授予工具权限。", "Used only by the Main Agent to match tasks; grants no tool access.")}</small><input value={(draft.capability_notes || []).join(", ")} onChange={e => setDraft({ ...draft, capability_notes: e.target.value.split(",").map(v => v.trim()).filter(Boolean) })} placeholder={tx("OCR、文档解析、文字提取", "OCR, document parsing, text extraction")} /></label>
          <label className="settings-field tool-field-wide">{tx("支持的任务类型", "Supported task types")} <small>{tx("Main Agent 据此分派任务。", "Main Agent uses these as routing guidance.")}</small><input value={(draft.allowed_task_types || []).join(", ")} onChange={e => setDraft({ ...draft, allowed_task_types: e.target.value.split(",").map(v => v.trim()).filter(Boolean) })} placeholder={tx("数据概况、CSV 导出", "Data profiling, CSV export")} /></label>
          <section className="agent-form-section tool-field-wide"><div className="agent-section-heading"><div><h3>{tx("直接分配工具", "Direct Tool Assignment")}</h3><p>{tx("独立于 Capability 的额外工具授权。Explicit Deny 优先于继承授权和直接授权。", "Extra tool grants outside Capabilities. Explicit Deny wins over inherited and direct grants.")}</p></div></div><AgentToolPermissions tools={registeredTools} agent={draft} onChange={allowed_tools => setDraft({ ...draft, allowed_tools })} deniedTools={draft.denied_tools || []} onDeniedChange={denied_tools => setDraft({ ...draft, denied_tools })} /></section>
          <section className="agent-permission-summary tool-field-wide"><div className="agent-section-heading"><div><h3>{tx("实际权限", "Effective Permissions")}</h3><p>{tx("最终权限 = (Capability Tools ∪ Direct Tools) − Denied Tools", "Effective = (Capability Tools ∪ Direct Tools) − Denied Tools")}</p></div></div><div className="agent-permission-summary-grid"><div><span>{tx("继承", "Inherited")}</span><strong>{inheritedToolNames.join(", ") || tx("无", "None")}</strong></div><div><span>{tx("直接授予", "Direct grants")}</span><strong>{(draft.allowed_tools || []).join(", ") || tx("无", "None")}</strong></div><div><span>{tx("明确禁止", "Explicit deny")}</span><strong>{(draft.denied_tools || []).join(", ") || tx("无", "None")}</strong></div><div><span>{tx("实际可用工具", "Effective tools")}</span><strong>{effectiveAdditionalTools.join(", ") || tx("无", "None")}</strong></div></div></section>
          <label className="settings-field tool-field-wide agent-prompt-field">{tx("角色指令（P2）*", "Role Instructions (P2) *")}<textarea required rows={12} value={draft.role_prompt || ""} onChange={e => setDraft({ ...draft, role_prompt: e.target.value })} placeholder={tx("定义 Agent 的角色、职责、工作原则和输出要求。", "Define the Agent's role, responsibilities, working principles and output requirements.")} /><small>{tx("这里编辑的内容会保存为该 Agent 实际使用的 Role Prompt，并在 Prompts 页面记一个新版本（可对比、回滚、恢复默认）。", "What you edit here is saved as the Role Prompt this Agent uses, and recorded as a new version on the Prompts page (compare, roll back or restore the default there).")}</small></label>
          {error && <div className="error-banner tool-field-wide">{error}</div>}
          <div className="agent-modal-footer tool-field-wide">{error && <div className="error-banner">{error}</div>}<div className="page-actions"><button type="button" className="secondary-action" onClick={closeEditor} disabled={saving}>{tx("取消", "Cancel")}</button><button className="primary-action" disabled={saving || !models.length}>{saving ? tx("正在保存…", "Saving…") : editing.mode === "create" ? tx("创建 Agent", "Create Agent") : tx("保存修改", "Save Changes")}</button></div></div>
        </form>
      </section>
    </div>}
    {error && <div className="error-banner">{error}</div>}{notice && <div className="settings-info">{notice}</div>}
    {!models.length && !modelsError && <div className="settings-info">{modelsLoading ? tx("正在加载已安装的 Ollama 模型…", "Loading installed Ollama models…") : tx("没有检测到已安装的 Ollama 模型。", "No installed Ollama models detected.")}</div>}
  </div>;
}

// Stop and Continue are one pair: a running project shows Stop, a paused one Continue.
// V2.21.0.0: a Task's structured specification — shown in Task details and editable by the user.
function parseTaskSpec(task) {
  try { const spec = typeof task?.spec_json === "string" ? JSON.parse(task.spec_json || "{}") : (task?.spec_json || {}); return spec && typeof spec === "object" ? spec : {}; } catch { return {}; }
}

function TaskSpecView({ task, checks }) {
  const spec = parseTaskSpec(task);
  if (!Object.keys(spec).length) return <p className="task-spec-empty">{tx("这个任务没有结构化规格（旧计划或手工创建）。可以点「编辑」补上。", "This task has no structured specification (older plan or created by hand). Use Edit to add one.")}</p>;
  const list = (items) => <ul>{items.map((item, index) => <li key={index}>{item}</li>)}</ul>;
  const planned = checks?.planned?.length ? checks.planned : (spec.checks || []).map(checkLine);
  return <div className="task-spec-view">
    {spec.goal && <section><h4>{tx("目标", "Goal")}</h4><p>{spec.goal}</p></section>}
    {spec.inputs?.length > 0 && <section><h4>{tx("输入", "Inputs")}</h4>{list(spec.inputs.map(item => `${item.file}${item.columns?.length ? ` — ${item.columns.join(", ")}` : ""}${item.source ? ` (${item.source})` : ""}`))}</section>}
    {spec.method?.length > 0 && <section><h4>{tx("方法", "Method")}</h4><ol>{spec.method.map((step, index) => <li key={index}>{step}</li>)}</ol></section>}
    {spec.pinned_choices?.length > 0 && <section><h4>{tx("固定选择", "Fixed choices")}</h4>{list(spec.pinned_choices)}</section>}
    {spec.outputs?.length > 0 && <section><h4>{tx("输出", "Outputs")}</h4>{list(spec.outputs.map(item => `${item.file}${item.must_contain ? `: ${item.must_contain}` : ""}`))}</section>}
    {spec.out_of_scope?.length > 0 && <section><h4>{tx("不做", "Out of scope")}</h4>{list(spec.out_of_scope)}</section>}
    {planned.length > 0 && <section><h4>{tx("合同检查（系统运行）", "Contract checks (run by the system)")}</h4>{list(planned)}</section>}
    {spec.review_points?.length > 0 && <section><h4>{tx("审查点（QA 看脚本回答）", "Review points (QA answers from the script)")}</h4>{list(spec.review_points)}</section>}
    {spec.reproducibility && <section><h4>{tx("可复现性", "Reproducibility")}</h4><p>{reproducibilityLabel(spec.reproducibility)}</p></section>}
    <section><h4>{tx("工作量", "Effort")}</h4><p>{effortLabel(spec.effort || "medium")}</p></section>
  </div>;
}

// V2.22.0.0: a structured check as one line (the overview sends the system's own wording).
const checkLine = (check) => typeof check === "string" ? check : `${check.type}: ${Object.entries(check).filter(([key]) => key !== "type").map(([key, value]) => `${key}=${typeof value === "object" ? JSON.stringify(value) : value}`).join(", ")}`;
const reproducibilityLabel = (value) => ({ exact: tx("精确：重跑结果完全一致", "Exact: a re-run gives the same result"), tolerance: tx("允许误差：迭代求解，小幅差异正常", "Tolerance: iterative solver, small differences are normal"), stochastic: tx("随机：必须固定随机种子", "Stochastic: the random seed must be fixed") }[value] || value);
const FAILURE_KIND_LABELS = { deliverable_defect: ["交付物缺陷", "Deliverable defect"], qa_incomplete: ["QA 未完成审查", "QA did not finish"], system_fault: ["系统故障", "System fault"], spec_problem: ["合同问题", "Contract problem"], stalled: ["卡住（已提前停止）", "Stuck (stopped early)"], budget_exhausted: ["预算用完", "Budget used up"] };
const effortLabel = (value) => ({ small: tx("小：轮数和时间为默认的 2/3", "Small: 2/3 of the default rounds and time"), medium: tx("中：默认轮数和时间", "Medium: the default rounds and time"), large: tx("大：轮数和时间为默认的 1.5 倍", "Large: 1.5× the default rounds and time") }[value] || value);
const failureKindLabel = (kind) => FAILURE_KIND_LABELS[kind] ? tx(...FAILURE_KIND_LABELS[kind]) : kind;

function TaskProgressNote({ progress }) {
  if (!progress) return null;
  const title = { stalled: tx("上次执行卡住，系统已提前停止", "The last attempt got stuck and was stopped early"), budget_exhausted: tx("上次执行用完预算，进度已保存", "The last attempt used its budget; progress is saved"), progress: tx("执行中途保存过进度并续跑", "Progress was checkpointed and the attempt continued") }[progress.kind] || progress.kind;
  const files = Object.keys(progress.files_written || {});
  const errors = Object.entries(progress.errors || {}).sort((a, b) => b[1] - a[1]).slice(0, 4);
  return <div className={`task-progress-note progress-${progress.kind}`}>
    <strong>{title}</strong><small>{formatLocalTime(progress.at)}{progress.effort ? ` · ${tx("工作量", "effort")} ${progress.effort}` : ""}{progress.tool_calls ? ` · ${progress.tool_calls} ${tx("次工具调用", "tool calls")}` : ""}</small>
    {progress.stuck_reason && <p>{tx("原因：", "Reason: ")}{progress.stuck_reason}</p>}
    {files.length > 0 && <p>{tx("已写出：", "Written: ")}{files.join(", ")}</p>}
    {errors.length > 0 && <ul>{errors.map(([sig, count]) => <li key={sig}>{sig} ×{count}</li>)}</ul>}
  </div>;
}

function TaskCheckResults({ checks }) {
  const latest = checks?.latest;
  if (!latest) return <p className="runtime-monitor-note">{tx("系统还没有对这个任务运行合同检查。", "The system has not run this task's contract checks yet.")}</p>;
  const mark = { pass: ["✓", tx("通过", "Passed")], fail: ["✗", tx("未通过", "Failed")], error: ["?", tx("未核实", "Unverified")] };
  return <div className="task-check-results">
    <div className="task-check-summary"><strong>{tx("合同检查", "Contract checks")}</strong><span>{tx(`通过 ${latest.passed} · 未通过 ${latest.failed} · 未核实 ${latest.unverified}`, `${latest.passed} passed · ${latest.failed} failed · ${latest.unverified} unverified`)}</span><small>{formatLocalTime(latest.created_at)}</small></div>
    <table><thead><tr><th></th><th>{tx("检查", "Check")}</th><th>{tx("期望", "Expected")}</th><th>{tx("实际", "Actual")}</th></tr></thead><tbody>
      {latest.results.map(item => <tr key={item.id} className={`check-${item.status}`}><td title={mark[item.status]?.[1]}>{mark[item.status]?.[0]}</td><td>{item.label}{item.message ? <small>{item.message}</small> : null}</td><td>{item.expected == null ? "—" : String(item.expected)}</td><td>{item.actual == null ? "—" : String(item.actual)}</td></tr>)}
    </tbody></table>
  </div>;
}

const linesOf = (text) => String(text || "").split("\n").map(line => line.trim()).filter(Boolean);

function TaskEditForm({ task, onSaved, onCancel }) {
  const spec = parseTaskSpec(task);
  const [form, setForm] = useState(() => ({
    name: task.name || "", description: task.description || "", completion_criteria: task.completion_criteria || "",
    goal: spec.goal || "",
    inputs: (spec.inputs || []).map(item => [item.file, (item.columns || []).join(", "), item.source || ""].join(" | ")).join("\n"),
    method: (spec.method || []).join("\n"),
    outputs: (spec.outputs || []).map(item => [item.file, item.must_contain || ""].join(" | ")).join("\n"),
    out_of_scope: (spec.out_of_scope || []).join("\n"),
    // Structured checks are edited as one JSON object per line; plain lines become review points.
    checks: (spec.checks || []).map(check => typeof check === "string" ? check : JSON.stringify(check)).join("\n"),
    review_points: (spec.review_points || []).join("\n"), pinned_choices: (spec.pinned_choices || []).join("\n"),
    reproducibility: spec.reproducibility || "", effort: spec.effort || "",
    reset: ["blocked", "rework_required", "not_started"].includes(task.status),
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const set = (key) => (event) => setForm(current => ({ ...current, [key]: event.target.type === "checkbox" ? event.target.checked : event.target.value }));
  const running = task.status === "in_progress";
  async function save() {
    setBusy(true); setError("");
    const nextSpec = {
      goal: form.goal.trim(),
      inputs: linesOf(form.inputs).map(line => { const [file, columns = "", source = ""] = line.split("|").map(part => part.trim()); return { file, columns: columns ? columns.split(",").map(item => item.trim()).filter(Boolean) : [], source }; }).filter(item => item.file),
      method: linesOf(form.method),
      outputs: linesOf(form.outputs).map(line => { const [file, ...rest] = line.split("|"); return { file: file.trim(), must_contain: rest.join("|").trim() }; }).filter(item => item.file),
      out_of_scope: linesOf(form.out_of_scope),
      checks: linesOf(form.checks).map(line => { if (!line.startsWith("{")) return line; try { return JSON.parse(line); } catch { return line; } }),
      review_points: linesOf(form.review_points), pinned_choices: linesOf(form.pinned_choices),
      ...(form.reproducibility ? { reproducibility: form.reproducibility } : {}),
      ...(form.effort ? { effort: form.effort } : {}),
    };
    const body = { name: form.name.trim(), description: form.description, completion_criteria: form.completion_criteria, spec: nextSpec,
                   change_reason: "Edited on the Tasks page" };
    if (form.reset) body.reset_for_rerun = true;
    try {
      const updated = await request(`/v1/tasks/${task.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      await onSaved?.(updated);
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  const field = (key, label, hint, rows = 3) => <label className="task-edit-field"><span>{label}</span>{hint && <small>{hint}</small>}<textarea rows={rows} value={form[key]} onChange={set(key)} /></label>;
  return <div className="task-edit-form">
    <label className="task-edit-field"><span>{tx("名称", "Name")}</span><input value={form.name} onChange={set("name")} /></label>
    {field("description", tx("描述", "Description"), "", 3)}
    {field("goal", tx("目标", "Goal"), tx("一句话：这个任务要达成什么", "One sentence: what this task achieves"), 2)}
    {field("inputs", tx("输入", "Inputs"), tx("每行一个：文件 | 列（逗号分隔）| 来源（task_key、upload 或 existing）", "One per line: file | columns (comma separated) | source (task_key, upload or existing)"), 3)}
    {field("method", tx("方法", "Method"), tx("每行一个步骤", "One step per line"), 5)}
    {field("outputs", tx("输出", "Outputs"), tx("每行一个：文件 | 必须包含的内容", "One per line: file | what it must contain"), 3)}
    {field("out_of_scope", tx("不做", "Out of scope"), tx("每行一条：属于其他任务的工作", "One per line: work that belongs to other tasks"), 2)}
    {field("pinned_choices", tx("固定选择", "Fixed choices"), tx("每行一条会改变结果的选择：缺失值处理、基准类别、时间范围、随机种子", "One per line: choices that change the numbers — missing values, baseline categories, time range, random seed"), 2)}
    {field("checks", tx("合同检查", "Contract checks"), tx("每行一个 JSON 检查（来自检查目录，系统运行）；写普通文字的行会变成审查点", "One JSON check per line (from the catalogue; the system runs them). A plain-text line becomes a review point"), 4)}
    {field("review_points", tx("审查点", "Review points"), tx("每行一个关于方法的问题，QA 读脚本回答（通过 / 不通过 / 不确定）", "One method question per line; QA answers it from the script (pass / fail / unknown)"), 2)}
    <label className="task-edit-field"><span>{tx("可复现性", "Reproducibility")}</span><select value={form.reproducibility} onChange={set("reproducibility")}><option value="">—</option><option value="exact">{reproducibilityLabel("exact")}</option><option value="tolerance">{reproducibilityLabel("tolerance")}</option><option value="stochastic">{reproducibilityLabel("stochastic")}</option></select></label>
    <label className="task-edit-field"><span>{tx("工作量", "Effort")}</span><select value={form.effort} onChange={set("effort")}><option value="">—</option><option value="small">{effortLabel("small")}</option><option value="medium">{effortLabel("medium")}</option><option value="large">{effortLabel("large")}</option></select></label>
    {field("completion_criteria", tx("完成标准", "Completion criteria"), "", 2)}
    <label className="task-edit-reset"><input type="checkbox" checked={form.reset} disabled={running} onChange={set("reset")} />{tx("保存后重置为「未开始」，按新内容重新执行（重试次数和 QA 一起重置）", "After saving, reset to Not started and run again with the new content (retries and QA reset too)")}</label>
    {running && <p className="project-error-text">{tx("任务正在运行。先停止执行再修改。", "This task is running. Stop the execution before editing it.")}</p>}
    {error && <p className="project-error-text">{error}</p>}
    <footer><button className="secondary-action" onClick={onCancel} disabled={busy}>{tx("取消", "Cancel")}</button><button className="primary-action" onClick={save} disabled={busy || running || !form.name.trim()}>{busy ? tx("保存中…", "Saving…") : tx("保存", "Save")}</button></footer>
  </div>;
}

function ExecutionRunToggle({ overview, projectId, conversationId, onDone }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!overview || !projectId) return null;
  const running = Boolean(overview.dispatch_worker_running || overview.active_run);
  const status = overview.latest_run?.status;
  const resumable = !running && (status === "paused" || status === "failed");
  if (!running && !resumable) return null;
  async function act() {
    setBusy(true); setError("");
    try {
      if (running) { if (!(await stopProjectFromChat({ project_id: projectId }, setError))) return; }
      else await resumeProjectFromChat({ project_id: projectId }, conversationId, setError);
      await onDone?.();
    } finally { setBusy(false); }
  }
  return <span className="execution-run-toggle">
    <button type="button" className={running ? "secondary-action danger-action" : "primary-action"} disabled={busy} onClick={act}>{busy ? "…" : running ? tx("⏹ 停止执行", "⏹ Stop execution") : tx("▶ 继续执行", "▶ Continue execution")}</button>
    {error && <small className="tool-problem-line">{error}</small>}
  </span>;
}

function AgentCapabilityAssignments({ catalog, agent, onChange }) {
  const selected = agent.capabilities || [];
  const toggle = (id, checked) => onChange(checked ? [...new Set([...selected, id])] : selected.filter(value => value !== id));
  return <div className="agent-capability-grid">
    {catalog.filter(item => item.assignable).map(item => <label className={`agent-permission-card ${selected.includes(item.capability_id) ? "selected" : ""}`} key={item.capability_id}>
      <input type="checkbox" checked={selected.includes(item.capability_id)} onChange={event => toggle(item.capability_id, event.target.checked)}/>
      <span className="agent-permission-card-content"><span className="agent-permission-card-title">{tx(item.name_zh || item.name, item.name)}<span className={`agent-risk risk-${String(item.risk_level || "low").toLowerCase()}`}>{enumText(item.risk_level || tx("低", "Low"))} {tx("风险", "risk")}</span>{item.status && item.status !== "available" && <span className="status-pill status-warning">{item.status === "disabled" ? tx("已停用", "Disabled") : tx("需要配置", "Needs setup")}</span>}</span><small>{tx(item.description_zh || item.description, item.description)}</small><span className="agent-grants-line">{tx("工具：", "Tools:")} {(item.grants_tools || []).join(", ") || tx("没有额外工具", "No additional tools")}</span>{item.status && item.status !== "available" && <small className="tool-problem-line">{(item.problems || []).join(" ")} {tx("在 Tool 页面处理之前，分配了也不会生效。", "Until this is fixed on the Tool page, assigning it has no effect.")}</small>}</span>
    </label>)}
    {catalog.some(item => !item.assignable) && <div className="agent-planned-note">{tx("计划中的 Capability 在 Tool 页面的「Capability」标签里可以看到，实现之后才能分配。", "Planned Capabilities are listed on the Tool page under Capability and can be assigned once they are implemented.")}</div>}
    {!catalog.some(item => item.assignable) && <div className="settings-info">{tx("当前没有可分配的能力。", "No assignable capabilities are currently available.")}</div>}
  </div>;
}

function AgentToolPermissions({ tools, agent, onChange, deniedTools, onDeniedChange }) {
  const selected = agent.allowed_tools || [];
  const denied = deniedTools || [];
  const toggle = (name, checked) => onChange(checked ? [...new Set([...selected, name])] : selected.filter(value => value !== name));
  const toggleDenied = (name, checked) => onDeniedChange(checked ? [...new Set([...denied, name])] : denied.filter(value => value !== name));
  const systemTools = [
    { name: "sqlite_modify", label: tx("SQLite 修改", "SQLite Modify"), description: "INSERT / UPDATE / DELETE / DDL", risk: "High" },
    { name: "workspace_modify", label: tx("工作区修改", "Workspace Modify"), description: tx("在授权的工作区里新建、写入、复制、移动、重命名", "Create / write / copy / move / rename in authorised workspace"), risk: "Medium" },
  ];
  const allToolNames = [...new Set(["sqlite_query", "workspace_list", "workspace_read", ...systemTools.map(item => item.name), ...tools.map(item => item.function_name)])];
  const ToolCard = ({ name, label, description, risk, checked, disabled, onToggle, mode }) => <label className={`agent-tool-card ${checked ? "selected" : ""} ${mode === "deny" ? "deny-card" : ""}`}>
    <input type="checkbox" checked={checked} disabled={disabled} onChange={event => onToggle(name, event.target.checked)}/><span className="agent-tool-card-copy"><strong>{label || name}</strong><small>{description || (mode === "deny" ? tx("禁止这个 Agent 使用该工具", "Deny this tool for this Agent") : tx("已启用 · 直接授予", "Enabled · Direct grant"))}</small></span>{risk && <span className={`agent-risk risk-${risk.toLowerCase()}`}>{risk}</span>}
  </label>;
  return <div className="agent-tool-permission-groups">
    <div className="agent-tool-group"><div className="agent-tool-group-heading"><strong>{tx("直接授予", "Direct grants")}</strong><span>{selected.length} {tx("已选", "selected")}</span></div><div className="agent-tool-card-grid">
      {systemTools.map(item => <ToolCard key={item.name} {...item} checked={selected.includes(item.name)} onToggle={toggle} />)}
      {tools.map(tool => <ToolCard key={tool.tool_id} name={tool.function_name} label={tool.name} description={tool.enabled ? tx("已启用 · 直接授予", "Enabled · Direct grant") : tx("已停用 · 先在工具管理里启用", "Disabled · Enable in Tool Management first")} checked={selected.includes(tool.function_name)} disabled={!tool.enabled} onToggle={toggle} />)}
      {!tools.length && <div className="agent-tool-empty">{tx("没有注册的自定义工具。", "No custom tools registered.")}</div>}
    </div></div>
    <div className="agent-tool-group agent-deny-group"><div className="agent-tool-group-heading"><div><strong>{tx("明确禁止", "Explicit Deny")}</strong><small>{tx("拒绝规则优先于 Capability 继承和 Direct Grant。", "Deny rules win over Capability inheritance and Direct Grants.")}</small></div><span>{denied.length} {tx("已禁止", "denied")}</span></div><div className="agent-tool-card-grid">
      {allToolNames.map(name => <ToolCard key={`deny-${name}`} name={name} checked={denied.includes(name)} onToggle={toggleDenied} mode="deny" />)}
    </div></div>
  </div>;
}


function fileGlyph(extension) {
  if ([".md", ".txt"].includes(extension)) return "▤";
  if ([".py", ".js", ".json"].includes(extension)) return "⌘";
  return "▧";
}

export default App;
