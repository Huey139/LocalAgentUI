# Security Policy

LocalAgentUI is an early-stage project. Do not expose it directly to the public internet or use it with sensitive production data without conducting an independent security review and adding appropriate deployment controls.

## Reporting a vulnerability

Please do not publish credentials, exploit details or personal data in a public issue. Until a dedicated private reporting channel is configured, contact the repository owner privately through the contact method listed on the repository profile.

## Security-sensitive areas

- Agent tool permissions, explicit denials and runtime enforcement.
- Approval and execution-authorisation checks.
- Local file access, workspace path containment and artifact downloads.
- API binding and local service exposure.
- Secrets in `.env`, logs, SQLite databases and workspace files.
- Third-party model/provider data handling.

## What the app does and does not protect

- The backend has no login. It listens on `127.0.0.1` only; anything that can reach that port can use the API. Do not bind it to another address or forward the port.
- `python_run` code runs in a separate process with a time limit and, on macOS, a sandbox profile that blocks the network and writes outside the project folder (`LOCAL_AGENT_PYTHON_SANDBOX`). It is a safety net for model mistakes, not a boundary against hostile code.
- File tools are limited to their scope (the chat's files, the project folder, the workspace); paths that leave the scope are refused, and ZIP extraction refuses entries that would.
- Keys from the Tool page are stored in `~/AgentWorkspace/.agent_state/secrets.json` with owner-only permissions and are shown only by their last four characters.
- Model calls go to the Ollama address you configure. If that is a remote server, your prompts and files go there.

## User precautions

- Keep the backend bound to localhost unless you have deliberately configured and reviewed remote access controls.
- Never commit `.env`, API keys, tokens, personal databases or workspace contents.
- Use least-privilege tool assignments and review write/delete permissions.
- Back up the SQLite database and workspace data before upgrades or reset operations.
