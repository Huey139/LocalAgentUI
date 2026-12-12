#!/bin/bash
set -Eeuo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
printf '\n[Local Agent] This will clear Chats, Projects, Proposals, Tasks, Discoveries, Workflows, Artifacts and execution history.\n'
printf '[Local Agent] Agent, Tool, Agent-Tool permission and Tool version configuration will be preserved.\n'
printf '[Local Agent] A timestamped database backup will be created automatically.\n\n'
read -r -p 'Type RESET TEST DATA to continue: ' CONFIRM
if [ "$CONFIRM" != "RESET TEST DATA" ]; then
  echo 'Cancelled. No database files were changed.'
  exit 0
fi
if [ -x "$ROOT/.venv/bin/python" ]; then
  "$ROOT/.venv/bin/python" -m backend.reset_test_data
else
  python3 -m backend.reset_test_data
fi
printf '\nBusiness/test data reset completed. Restart LocalAgentUI to continue.\n'
read -r -p 'Press Return to close...' _
