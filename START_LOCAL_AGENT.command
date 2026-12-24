#!/bin/bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
RUN_DIR="$ROOT/.local-agent-run"
. "$ROOT/scripts/ui_language.sh" 2>/dev/null || t() { printf "%s" "$2"; }
mkdir -p "$RUN_DIR"

# ============================================================
# Logging Configuration (edit these values before starting)
# ============================================================
LOG_ENABLED=true                 # true / false
LOG_MODE="NORMAL"                # FULL / NORMAL / ERROR_ONLY / DISABLED
LOG_LEVEL=""                     # Optional override: DEBUG / INFO / WARNING / ERROR / CRITICAL
LOG_ACCESS_ENABLED=true          # HTTP access log channel
LOG_RUNTIME_ENABLED=true         # Model Runtime log channel
LOG_PAYLOAD_ENABLED=true         # Full redacted HTTP/Ollama JSON payload trace (diagnostic; may contain private prompts)
LOG_PAYLOAD_MAX_BYTES=524288     # Maximum bytes per captured payload before truncation
LOG_MAX_SIZE_MB=10               # Per-file rotation size
LOG_BACKUP_COUNT=10              # Rotated files retained per channel

export LOG_ENABLED LOG_MODE LOG_LEVEL
export LOG_ACCESS_ENABLED LOG_RUNTIME_ENABLED LOG_PAYLOAD_ENABLED LOG_PAYLOAD_MAX_BYTES
export LOG_MAX_SIZE_MB LOG_BACKUP_COUNT
export LOCAL_AGENT_RUN_DIR="$RUN_DIR"

BACKEND_LOG="$RUN_DIR/backend-startup.stderr.log"
FRONTEND_LOG="$RUN_DIR/frontend.log"

say() { printf "\n[Local Agent] %s\n" "$1"; }
fail() { say "$(t "错误：" "Error: ")$1"; read -r -p "$(t "按回车关闭窗口..." "Press Return to close this window...")" _; exit 1; }

export NVM_DIR="${NVM_DIR:-$HOME/.nvm}"
if [ -s "$NVM_DIR/nvm.sh" ]; then . "$NVM_DIR/nvm.sh"; fi

command -v python3 >/dev/null 2>&1 || fail "$(t "找不到 python3。" "python3 was not found.")"
command -v node >/dev/null 2>&1 || fail "$(t "找不到 Node.js。" "Node.js was not found.")"
command -v npm >/dev/null 2>&1 || fail "$(t "找不到 npm。" "npm was not found.")"

port_is_listening() {
  lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
}

process_cwd() {
  lsof -a -p "$1" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -n 1
}

is_our_listener() {
  local port="$1" expected_cwd="$2" expected_cmd="$3" pids pid cwd cmd
  pids="$(lsof -nP -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
  [ -n "$pids" ] || return 1
  while IFS= read -r pid; do
    [ -n "$pid" ] || continue
    cwd="$(process_cwd "$pid")"
    cmd="$(ps -ww -p "$pid" -o command= 2>/dev/null || true)"
    if [ "$cwd" = "$expected_cwd" ] && [[ "$cmd" == *"$expected_cmd"* ]]; then
      return 0
    fi
  done <<< "$pids"
  return 1
}

say "$(t "项目目录：$ROOT" "Project folder: $ROOT")"
say "$(t "检查并启动后端（端口 8000）..." "Checking and starting the backend (port 8000)...")"
if port_is_listening 8000; then
  is_our_listener 8000 "$ROOT" "backend.run" || fail "$(t "端口 8000 已被其他程序占用；为避免误操作，没有启动或关闭该进程。" "Port 8000 is used by another program; to be safe, it was neither started nor stopped.")"
  say "$(t "检测到本项目后端已经运行，不重复启动；日志配置变更需停止后重新启动才会生效。" "The backend of this project is already running, so it was not started again. Log setting changes apply after a stop and restart.")"
else
  if [ ! -d "$ROOT/.venv" ]; then
    say "$(t "首次运行：创建 Python 虚拟环境..." "First run: creating the Python virtual environment...")"
    python3 -m venv "$ROOT/.venv" || fail "$(t "创建 Python 虚拟环境失败。" "Could not create the Python virtual environment.")"
  fi

  # Reconcile the venv whenever requirements.txt changes. The previous
  # launcher checked only uvicorn/fastapi, so newly added packages such as
  # openpyxl could be omitted from an existing environment.
  REQUIREMENTS_FILE="$ROOT/backend/requirements.txt"
  REQUIREMENTS_HASH="$(shasum -a 256 "$REQUIREMENTS_FILE" | awk '{print $1}')"
  REQUIREMENTS_HASH_FILE="$ROOT/.venv/.requirements.sha256"
  INSTALLED_REQUIREMENTS_HASH="$(cat "$REQUIREMENTS_HASH_FILE" 2>/dev/null || true)"
  if [ "$REQUIREMENTS_HASH" != "$INSTALLED_REQUIREMENTS_HASH" ] || \
     ! "$ROOT/.venv/bin/python" -c "import uvicorn, fastapi, openpyxl" >/dev/null 2>&1; then
    say "$(t "检查到后端依赖需要同步，正在安装 requirements.txt..." "Backend dependencies changed; installing requirements.txt...")"
    "$ROOT/.venv/bin/python" -m pip install --quiet -r "$REQUIREMENTS_FILE" || fail "$(t "安装后端依赖失败。" "Installing the backend dependencies failed.")"
    "$ROOT/.venv/bin/python" -c "import uvicorn, fastapi, openpyxl" >/dev/null 2>&1 || fail "$(t "后端依赖验证失败。" "The backend dependencies could not be verified.")"
    printf '%s\n' "$REQUIREMENTS_HASH" > "$REQUIREMENTS_HASH_FILE"
  fi
  (
    cd "$ROOT"
    nohup "$ROOT/.venv/bin/python" -m backend.run >/dev/null 2>>"$BACKEND_LOG" </dev/null &
    echo $! > "$RUN_DIR/backend.pid"
  )
fi

say "$(t "检查并启动前端（端口 5173）..." "Checking and starting the frontend (port 5173)...")"
if port_is_listening 5173; then
  is_our_listener 5173 "$ROOT/frontend" "vite" || fail "$(t "端口 5173 已被其他程序占用；为避免误操作，没有启动或关闭该进程。" "Port 5173 is used by another program; to be safe, it was neither started nor stopped.")"
  say "$(t "检测到本项目前端已经运行，不重复启动。" "The frontend of this project is already running, so it was not started again.")"
else
  if [ ! -d "$ROOT/frontend/node_modules" ]; then
    say "$(t "首次运行：安装前端依赖（可能需要几分钟）..." "First run: installing frontend dependencies (this can take a few minutes)...")"
    (cd "$ROOT/frontend" && npm install) || fail "$(t "前端依赖安装失败。" "Installing the frontend dependencies failed.")"
  fi
  (
    cd "$ROOT/frontend"
    nohup npm run dev -- --host 127.0.0.1 >"$FRONTEND_LOG" 2>&1 </dev/null &
    echo $! > "$RUN_DIR/frontend.pid"
  )
fi

# V2.22.2.2: wait up to 60 s for each port instead of a fixed 3 s; the first start after
# an update (migrations, imports) can take longer, and a slow start is not a failure.
wait_for_port() {
  for _ in $(seq 1 60); do
    port_is_listening "$1" && return 0
    sleep 1
  done
  return 1
}
say "$(t "等待服务就绪（最多 60 秒）..." "Waiting for the services (up to 60 seconds)...")"
wait_for_port 8000 || { say "$(t "后端未能启动。最近日志：" "The backend did not start. Latest log:")"; tail -n 35 "$BACKEND_LOG" 2>/dev/null || true; fail "$(t "后端启动失败。" "The backend failed to start.")"; }
wait_for_port 5173 || { say "$(t "前端未能启动。最近日志：" "The frontend did not start. Latest log:")"; tail -n 35 "$FRONTEND_LOG" 2>/dev/null || true; fail "$(t "前端启动失败。" "The frontend failed to start.")"; }

say "$(t "日志模式" "Log mode"): $([ "${LOG_ENABLED:-false}" = "true" ] && echo "${LOG_MODE:-NORMAL}" || echo "DISABLED"); Payload Trace: ${LOG_PAYLOAD_ENABLED:-false}; $(t "日志目录" "log folder"): $RUN_DIR/logs"
say "$(t "Local Agent 已启动。" "Local Agent is running.")"
say "$(t "前端" "Frontend"): http://127.0.0.1:5173"
say "$(t "后端" "Backend"): http://127.0.0.1:8000"
if ! curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  say "$(t "提醒：暂未检测到 Ollama 服务。聊天模型可能无法响应，请先启动 Ollama。" "Note: Ollama was not found. Models may not answer; start Ollama first.")"
else
  say "$(t "Ollama 服务可访问。" "Ollama is reachable.")"
fi
open "http://127.0.0.1:5173" >/dev/null 2>&1 || true
say "$(t "关闭服务请双击同级目录中的 STOP_LOCAL_AGENT.command。" "To stop the services, double-click STOP_LOCAL_AGENT.command in the same folder.")"
read -r -p "$(t "启动完成。按回车关闭此窗口（服务会继续运行）..." "Started. Press Return to close this window (the services keep running)...")" _
