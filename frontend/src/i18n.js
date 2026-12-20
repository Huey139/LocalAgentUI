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
