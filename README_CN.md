# LocalAgentUI

**本地优先的 AI 团队：Main Agent 负责规划，Specialist Agent 负责执行，QA Agent 负责检查——全部在你自己的 Mac 上通过 Ollama 运行。**

[English](README.md) · [更新日志](CHANGELOG.md) · [版本说明](docs/releases/README.md)

> **状态：实验性项目，持续开发中（当前版本 V2.16.0.0）。** 主要在 macOS（Apple Silicon）上开发和测试，使用 `qwen3:1.7b`、`qwen3.5:4b` 等小型本地模型。不同版本之间 API 和数据库结构可能变化。

![对话中的项目完成通知](docs/images/chat.png)

## 它能做什么

你在 Chat 里描述需求，LocalAgentUI 判断这是一个简单问题、一次性任务，还是一个真正的项目：

1. **对话** —— 普通提问和交流，由 Main Agent 直接回答。
2. **临时任务** —— 有边界的查询或操作（SQL 查询、查看文件、计算、联网搜索），使用已注册的工具，不创建项目记录。
3. **项目** —— 当你需要一个交付物（例如"帮我做一个销售报表项目"），Main Agent 会弹出项目确认卡片，点一下即创建项目并开始执行。

项目执行过程中：

- Main Agent 生成**任务计划**，并把每个任务分配给内置的 **Specialist**（Data Analyst、Developer、Excel Specialist、File Manager、Research Agent、SQL Agent）。
- Specialist 在**后台 Worker** 中逐个运行，每个任务都有独立的上下文、工具调用记录和产出文件，文件保存在 `~/AgentWorkspace/workspaces/<project_id>/artifacts/`。
- 独立的 **QA Agent** 用只读工具检查每个结果：通过则任务完成，不通过则在限定次数内返工。
- 项目完成、暂停或失败时，会**自动在项目 Chat 里发送通知**，列出交付物、任务结果和项目文件夹，并提供"打开文件夹"、"下载文件"、"继续执行"等按钮。

![项目 Workspace](docs/images/project-workspace.png)

## 功能一览

| 模块 | 内容 |
|---|---|
| Chat | 分类（`Project`、`Chat` 及自定义分类）、置顶、重命名、附件、自动打开上次对话、上下文预算查看 |
| Projects | 从 Chat 确认卡片创建项目；Overview、Execution（任务计划、QA、运行监控）、Team、Project Prompt（P4）、Knowledge（P5）页签 |
| Agents | 设置 Main Agent 模型；启用、停用、编辑或新增 Specialist，可单独配置模型、能力和工具 |
| Tools | 项目工作区内的文件管理、Excel 读写、在项目工作区执行 Python、只读 SQL、CSV/JSON 导入、聊天记录查询、可选的 SerpApi 搜索、自定义 HTTPS API 工具 |
| Workspace | 浏览、上传和整理本地工作区文件 |
| 治理 | 后端强制的工具权限、明确的执行授权、持久化的 QA 证据、审计事件 |
| 持久化 | SQLite 加版本化迁移；聊天记录、摘要、项目、任务、运行记录和产出物都保存在本机 |

![Execution 页面](docs/images/execution.png)

## 环境要求

- macOS（主要平台，其他系统未测试）
- Python 3.10+
- Node.js 20.19+ 或 22.13+，以及 npm
- [Ollama](https://ollama.com)，并至少下载一个本地模型
- Git

## 快速开始

```bash
# 1. 下载模型
ollama pull qwen3:1.7b        # 也可以用更大的，例如 qwen3.5:4b

# 2. 获取代码
git clone https://github.com/Huey139/LocalAgentUI.git
cd LocalAgentUI

# 3. 可选：覆盖默认配置（模型、Ollama 地址、SerpApi Key、工作区路径）
cp .env.example .env

# 4. 启动
chmod +x START_LOCAL_AGENT.command STOP_LOCAL_AGENT.command
./START_LOCAL_AGENT.command
```

启动脚本的工作：

- 创建项目自己的 `.venv`；`backend/requirements.txt` 有变化时自动安装后端依赖。
- 首次运行时安装前端依赖。
- 同时启动前后端。

也可以在 Finder 里直接双击这两个 `.command` 文件。

- 界面：<http://127.0.0.1:5173>
- API：<http://127.0.0.1:8000>（交互式文档在 `/docs`）
- 停止：`./STOP_LOCAL_AGENT.command`

### 试一试

在 Chat 中输入：

> 帮我做一个销售报表项目：生成 20 条随机销售数据，汇总后输出 sales_report.xlsx

确认项目卡片后，执行在后台进行，4B 模型大约需要几分钟。完成后，项目 Chat 中会出现结果通知和 Excel 文件。

## 配置

| 变量 | 默认值 | 用途 |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Ollama 地址 |
| `OLLAMA_MODEL` | `qwen3:1.7b` | Main Agent 和内置 Specialist 的默认模型（可在 Agents 页面单独修改） |
| `AGENT_WORKSPACE` | `~/AgentWorkspace` | 项目工作区、产出物和 Agent 状态 |
| `LOCAL_AGENT_DB_PATH` | `data/local_agent.db` | SQLite 数据库 |
| `SERPAPI_API_KEY` | — | 可选，联网搜索 |

日志选项在 `START_LOCAL_AGENT.command` 文件开头。更多说明见 [配置](docs/CONFIGURATION.md) 和 [故障排查](docs/TROUBLESHOOTING.md)。

## 架构

```text
frontend/  React + Vite 界面（Chat、Projects、Workspace、Agents、Tools、Capabilities、Settings）
backend/
  main.py                  FastAPI 应用、Chat 接口、Main Agent 循环、项目工具
  project_api.py           项目、任务、团队、概览 API
  orchestration/           后台执行 Worker、QA 调度、Chat 通知
  agents/                  Agent 注册、Specialist 运行时和调度
  tools/                   文件、Excel、Python、SQL、聊天记录工具
  prompts/roles/           Main Agent 和各 Specialist 的角色提示词
  migrations/              版本化 SQLite 迁移
  tests/                   pytest 测试
docs/      安装、配置、架构、版本说明
```

更多：[架构概览](docs/architecture/README.md) · [提示词架构](docs/architecture/PROMPT_ARCHITECTURE.md) · [对话记忆](docs/CONVERSATION_MEMORY.md)。

## 开发

```bash
.venv/bin/python -m pytest -q backend/tests   # 后端测试
cd frontend && npm run build                  # 前端生产构建
```

版本号保存在 `VERSION`（后端读取，并显示在侧边栏）和 `frontend/package.json`。每次发版都在 [CHANGELOG.md](CHANGELOG.md) 顶部新增一条记录。

## 数据与隐私

所有数据都在本地处理：

- 模型请求只发送到你配置的 Ollama 地址。
- 只有配置了 Key，搜索请求才会发送到 SerpApi。
- 数据库（`data/`）、工作区、日志（`.local-agent-run/`）和 `.env` 已被 Git 忽略，不要提交到公开仓库。

## 许可证

[Apache License 2.0](LICENSE)
