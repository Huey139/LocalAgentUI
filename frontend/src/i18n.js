// Interface language for the frontend's own text (labels, hints, notices).
// It follows Settings → Language ("follow system" uses the browser language).
// Usage: tx("中文", "English"). The App re-renders when the language changes.
let uiLanguage = (typeof navigator !== "undefined" && /^zh/i.test(navigator.language || "")) ? "zh" : "en";

export function setUiLanguage(language) {
  if (!language) return;
  const next = /^zh/i.test(String(language)) ? "zh" : "en";
  if (next === uiLanguage) return;
  uiLanguage = next;
  if (typeof window !== "undefined") window.dispatchEvent(new Event("localagent:ui-language"));
}

export function uiIsZh() {
  return uiLanguage === "zh";
}

export function tx(zh, en) {
  return uiLanguage === "zh" ? zh : en;
}

// V2.22.11.0: backend values shown in the interface (statuses, priorities, review states) in the
// interface language. Unknown values are shown as they are, with underscores as spaces.
const ENUM_ZH = {
  draft: "草稿", pending: "待处理", ready: "就绪", unknown: "未知", validated: "已验证", registered: "已登记",
  critical: "紧急", high: "高", medium: "中", low: "低",
  active: "生效", inactive: "未生效", proposed: "待确认", archived: "已归档", candidate: "候选", missing: "缺失",
  approved: "已批准", rejected: "已拒绝", completed: "已完成", failed: "失败", succeeded: "成功", running: "运行中",
  queued: "排队中", cancelled: "已取消", interrupted: "已中断", paused: "已暂停", blocked: "受阻",
  not_started: "未开始", in_progress: "进行中", under_review: "审核中", rework_required: "需返工",
  accepted: "已通过", revision_requested: "要求修改", passed: "通过", pass: "通过", fail: "不通过",
  idle: "空闲", available: "可用", assigned: "已分配", working: "工作中", planned: "计划中", superseded: "已被替代",
  delivered: "已交付", on_hold: "暂停", saved: "已保存", submitted: "已提交", formed: "已组建", confirmed: "已确认",
  needs_setup: "需要配置", disabled: "已停用", enabled: "已启用", none: "无", loaded: "已加载",
};
export function enumText(value) {
  if (value === null || value === undefined || value === "") return value;
  const key = String(value);
  const english = key.replaceAll("_", " ");
  return tx(ENUM_ZH[key] || ENUM_ZH[key.toLowerCase()] || english, english);
}

// Project status labels: the English label stays the internal key (filters and CSS classes use it).
const STATUS_ZH = {
  New: "新建", "Pending Approval": "待批准", "Ready to Start": "可以开始", Executing: "执行中", Paused: "已暂停",
  Blocked: "受阻", Failed: "失败", Completed: "已完成", Archived: "已归档", Cancelled: "已取消", Unknown: "未知",
  "Not Started": "未开始", "In Progress": "进行中", "Under Review": "审核中", "Rework Required": "需返工",
  "Context Mismatch": "上下文不一致", Loaded: "已加载", "Not Loaded": "未加载",
};
export function statusText(label) {
  return tx(STATUS_ZH[label] || label, label);
}
