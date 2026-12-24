# Language of the start/stop scripts' messages: the same choice as Settings → Language (V2.22.11.1).
# "Follow system" uses the language the browser reported, then the macOS language, then English.
# Usage after sourcing: t "中文" "English"
ui_language_detect() {
  local settings="${AGENT_WORKSPACE:-$HOME/AgentWorkspace}/.agent_state/ui_settings.json"
  local value=""
  if [ -f "$settings" ] && command -v python3 >/dev/null 2>&1; then
    value="$(python3 - "$settings" <<'PY' 2>/dev/null
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    data = {}
language = data.get("language") or "system"
print(data.get("system_language") or "" if language == "system" else language)
PY
)"
  fi
  if [ -z "$value" ]; then
    value="$(defaults read -g AppleLanguages 2>/dev/null | tr -d ' \n"(),' | cut -c1-5)"
  fi
  case "$value" in
    zh*|ZH*) UI_ZH=1 ;;
    *) UI_ZH=0 ;;
  esac
}
t() { if [ "${UI_ZH:-0}" = "1" ]; then printf "%s" "$1"; else printf "%s" "$2"; fi; }
ui_language_detect
