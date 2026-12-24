# LocalAgentUI

**在自己 Mac 上运行的本地 AI 团队：Main Agent 把需求变成项目计划，Specialist Agent 动手完成，QA Agent 检查结果。全部基于 Ollama 本地模型，不用云端模型。**

[English](README.md) · [更新日志](CHANGELOG.md) · [文档](docs/README.md)

> **状态：实验性，持续开发中（当前版本 2.22.12.1）。** 主要在 macOS（Apple Silicon，8 GB）上，用 `qwen3.5:4b`、`qwen3:1.7b` 等小模型开发和测试。不同版本之间 API 和数据库结构可能变化。

![带需求清单的立项卡片](docs/images/chat.png)

## 为什么做 LocalAgentUI

小型本地模型也能做实际的工作，比如清洗数据、做回归、生成 Excel 或 PDF 报告，前提是外围系统替它做好它自己做不稳的事：分小步规划、每一步只给必要的上下文、用代码检查结果、失败后不用从头再来。LocalAgentUI 就是这样一套系统，按照 Anthropic 和 OpenAI 公开的 Agent 工程方法设计，并针对几十亿参数的小模型做了调整。

## 能做什么

在对话里说出你要什么，Main Agent 每一轮判断属于哪种情况：

1. **对话**：提问和交流。
2. **临时任务**：用已注册的工具完成一次性的查询或操作（SQL 查询、查看文件、计算、联网搜索），不建项目。
3. **项目**：当你要的是交付物（如「分析这份销售数据并预测下月营收」），Main Agent 起草一个项目让你确认。

## 一个项目怎么跑

**1. 立项：先说清楚交付什么。**
Main Agent 起草项目卡片：编号的需求清单（R1、R2……）、交付物和输入文件。直接用话修改（「去掉 R3，加一张分地区的图」），Main Agent 会改写整份草稿，卡片会标出本次改动。输入文件按文件名在你的上传、项目文件夹和你授权的目录里查找，逐个核对（行数、列或工作表、SHA-256）。有输入文件缺失或不确定时，不能开始执行。

**2. 规划：小模型能执行的计划。**
分步规划器先思考，再列出任务、依赖和任务之间传递的文件，然后给每个任务写一份契约：目标、输入、方法、固定选择（缺失值处理、时间范围、数据划分、随机种子等）、输出、不做的范围、工作量，以及从系统可执行的检查目录中选出的结构化检查（`columns`、`row_count`、`sum_equals`、`value_between` 等）。一个计划最多 8 个任务，含最后一个总体验收的 QA 任务，更大的项目分阶段做。保存前系统会用数据的真实列名校验计划。任务可以在执行页面直接编辑，也可以在项目对话里说（「把任务 3 改成按月预测，重新跑」）。

**3. 执行：Specialist 各自独立工作。**
后台按计划顺序执行任务。每个 Specialist 只看到自己的任务、输入和前序任务的输出。开工前会要求它根据真实数据说明「怎样算完成」，系统再用实际文件核对这些标准。它在沙箱里写 Python，运行本任务的检查（`run_task_checks`），失败就修。每次尝试结束后，系统自己再跑一遍契约。脚本出错时，系统给出出错的行和已安装库的真实文档，让它修改原脚本而不是重写。是否停止看进展而不看时钟：卡住的尝试会提前停下，预算用完但仍在推进的尝试会从检查点继续。

**4. QA：方法审查，结论由系统复核。**
QA 拿到契约检查结果、带行号的 Specialist 脚本和固定选择，审查的是方法（是否用了原始数据？分组对不对？基准对不对？），而不是把工作重做一遍。QA 的结论本身也会被检查：证据里的每个数字都必须来自它实际读到的工具结果，判定通过必须有打开过交付物的记录。Specialist 可以对 QA 的意见提出异议，由 Main Agent 裁决一次；裁决不了就暂停，由你决定。

**5. 交付与后续。**
项目完成、暂停或失败时，项目对话里会出现通知，列出交付物、各任务结果和项目文件夹，并带有打开文件夹、下载文件、继续执行的按钮。项目随时可以停止，之后再继续。问到结果（「回归的 R² 是多少？」）时，回答来自项目文件，回答里的每个数字都会对照这些文件检查，没算过的值会直接说没算过。成功的项目可以保存为 **Playbook**，下次遇到类似需求时复用。

![项目工作区与交付文件](docs/images/project-workspace.png)

## 功能一览

| 模块 | 内容 |
|---|---|
| 对话 | 分类（`Project`、`Chat` 和自定义分类）、置顶、重命名、公式显示（KaTeX）、显示上下文窗口被什么占用的 Context 面板、上下文压缩、重新打开上次的对话 |
| 文件输入与输出 | 可附加各种常见文件：Word、Excel、CSV、PDF（文字、表格，扫描页走 OCR）、PowerPoint、图片、文本和代码、ZIP 压缩包，完整读取，按原文语言展示。结果可要求任意格式（Word、Excel、CSV、PDF、PowerPoint、Markdown、HTML、JSON、文本），每个文件都有下载按钮；一次要多个格式时，内容来自同一份。可打包和解压 ZIP，可把整个项目下载成一个 ZIP。图片可缩放、裁剪、旋转、转换格式、拼接，也可以问图里是什么 |
| 项目 | 带需求清单和输入文件核对的确认卡片；概览、执行（计划、任务契约、QA、运行监控、停止/继续）、团队、项目 Prompt、知识库等页签 |
| Agent | Main Agent，内置 Specialist（Data Analyst、Developer、Excel Specialist、File Manager、Research Agent、SQL Agent）和 QA Agent；每个都有自己的模型、能力和工具；可新增、编辑、移除和恢复；不同 Agent 可以用不同模型 |
| 工具 | 内置工具组（文件、文件导出、压缩包、图片、Excel、Python、数据库查询与修改、联网搜索、PDF 读取、OCR）、自定义 HTTPS API 工具、存放在仓库之外的密钥、能力总览、Python 库管理（批准清单、一键安装、Agent 申请安装） |
| Prompts | 项目层以上的所有 prompt 集中在一个页面：编辑、版本历史、恢复默认、按输入预算检查；还包括 Playbook 和按步骤的模型设置页签 |
| 设置 | 语言（中文、英文或跟随系统；页面、提示信息、启动脚本和模型自己说的话都跟着它，专有名词和原文内容保持原样）、时区与位置、QA 分歧的处理方式、模型与上下文预算、按步骤的思考模式 |
| 工作区 | 浏览、上传、整理本地工作区里的文件；项目文件夹按项目名称显示 |
| 治理 | 后端强制的工具权限、明确的执行授权、受限的 `python_run`、由系统执行的任务契约、保存的 QA 证据、审计事件 |
| 持久化 | SQLite 加版本化迁移：对话、摘要、项目、任务、执行记录和产出物都留在本机 |

![执行页面：任务、分配的 Specialist 和 QA 结果](docs/images/execution.png)

![Prompt 管理：分层 prompt 与版本](docs/images/prompts.png)

## 已知局限

- 检查对结构性错误（文件缺失、列不对、合计对不上）很可靠，对分析本身的错误还不够：项目可能通过所有检查，模型或报告里的数字仍然是错的。关键结果请自己核对。
- 书面报告里的数字会和项目的数据文件核对，但找不到出处的数字目前只作为警告交给 QA，不会判失败；图表还不核对。
- 小模型的任务尝试失败率仍然不低（工具轮次用完、工具调用格式错误），一个项目通常要按一次或几次「继续执行」。见[故障排查](docs/TROUBLESHOOTING.md)。
- 在 8 GB 的 Mac 上用 4B 模型，多步骤的分析项目可能要跑好几个小时。
- 目前只支持一个 Ollama 服务地址，所有 Agent 用同一个。
- 还没有定时任务、通知和邮件功能，见[路线图](ROADMAP.md)。
- 本地 API 没有登录，只应从同一台 Mac 访问。

## 环境要求

- macOS（主要平台，其他系统未测试）
- Python 3.10+
- Node.js 20.19+ 或 22.13+，以及 npm
- [Ollama](https://ollama.com)，至少一个本地模型
- Git

## 快速开始

先拉取模型（4B 模型的规划质量明显好于 1.7B）：

```bash
ollama pull qwen3.5:4b
```

获取代码并启动：

```bash
git clone https://github.com/Huey139/LocalAgentUI.git
cd LocalAgentUI
chmod +x START_LOCAL_AGENT.command STOP_LOCAL_AGENT.command
./START_LOCAL_AGENT.command
```

启动脚本会创建项目内的 `.venv`，在 `backend/requirements.txt` 变化时安装后端依赖，首次运行时安装前端依赖，然后启动前后端。也可以在 Finder 里双击 `.command` 文件。

- 界面：<http://127.0.0.1:5173>
- API：<http://127.0.0.1:8000>（交互式文档在 `/docs`）
- 停止：`./STOP_LOCAL_AGENT.command`

做数据分析和 PDF/Word 报告需要可选的 Python 库，首次启动后安装（也可以在 **Tools → Built-in tools → Python → Libraries** 里安装）：

```bash
.venv/bin/python -m pip install -r requirements-analysis.txt
```

大多数情况下不需要 `.env`。如果要改默认模型、Ollama 地址或工作区目录，把 `.env.example` 复制为 `.env` 再修改。联网搜索的密钥在 Tool 页面填写。

### 试一试

在对话里附上一份销售数据 CSV，然后输入例如：

> 分析这份销售数据：清洗数据、看月度趋势、用回归预测下月营收，交付一份 PDF 报告。

核对卡片上的需求清单后确认。执行在后台进行，用 4B 模型跑这样规模的项目需要一段时间。进度在执行页面查看，完成后结果通知和报告会出现在项目对话里。

## 配置

| 变量 | 默认值 | 用途 |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Ollama 地址 |
| `OLLAMA_MODEL` | `qwen3:1.7b` | Main Agent 和内置 Specialist 的默认模型（可在 Agent 页面逐个修改） |
| `AGENT_WORKSPACE` | `~/AgentWorkspace` | 项目工作区、产出物和 Agent 状态 |
| `LOCAL_AGENT_DB_PATH` | `data/local_agent.db` | SQLite 数据库 |
| `LOCAL_AGENT_MAX_PLAN_TASKS` | `8` | 一个计划的任务上限（含最后的 QA 任务） |
| `LOCAL_AGENT_PROJECT_TIME_BUDGET_SECONDS` | `10800` | 单次执行的时长上限，到达后暂停 |
| `SERPAPI_API_KEY` | — | 可选，优先于 Tool 页面里填写的 SerpApi 密钥 |

日志选项在 `START_LOCAL_AGENT.command` 顶部。全部选项见[配置说明](docs/CONFIGURATION.md)，常见问题见[故障排查](docs/TROUBLESHOOTING.md)。

## 架构

```text
frontend/                React + Vite 界面（对话、项目、工作区、Agent、工具、Prompts、设置）
backend/
  main.py                FastAPI 应用、对话接口、Main Agent 循环
  project_api.py         项目、任务、团队、概览 API
  services/              立项、输入文件解析、规划器、任务规格、需求清单、Playbook、结果问答
  orchestration/         后台执行、任务契约与检查、QA 分派与复核、通知
  agents/                Agent 注册表、Specialist 运行时、进展与卡住检测
  tools/                 文件读取与导出、ZIP、图片、OCR、Excel、Python 沙箱、SQL、联网搜索、API 工具、清单
  prompts/               分层 prompt：系统、角色、流程指引、参考卡片
  core/                  Ollama 客户端、语言层与消息目录、按步骤的生成设置、日志
  db/                    版本化 SQLite 迁移
  evals/                 轨迹评估
  tests/                 pytest 测试
docs/                    安装、配置、架构、版本说明
examples/                带预期结果的 Excel 示例项目
```

更多内容（英文）：[架构概览](docs/architecture/README.md) · [项目执行](docs/architecture/PROJECT_EXECUTION.md) · [Agent 与工具](docs/architecture/AGENTS_AND_TOOLS.md) · [Prompt 架构](docs/architecture/PROMPT_ARCHITECTURE.md) · [上下文与文件](docs/architecture/CONTEXT_AND_FILES.md) · [数据库](docs/architecture/DATABASE.md) · [对话记忆](docs/CONVERSATION_MEMORY.md)。下一步计划见[路线图](ROADMAP.md)（英文）。

## 开发

后端测试（使用脚本化的模型，不会调用本机 Ollama）：

```bash
.venv/bin/python -m pytest -q backend/tests
```

前端生产构建：

```bash
cd frontend && npm run build
```

版本号分四位 `A.B.C.D`：第二位是大的调整，第三位是新功能或需求，第四位是 bug 修复。版本号写在 `VERSION` 和 `frontend/package.json`。参见 [CHANGELOG.md](CHANGELOG.md) 和[发布流程](docs/GITHUB_RELEASE_CHECKLIST.md)。

## 数据与隐私

所有内容都在本地运行。模型请求只发往你配置的 Ollama 地址；只有填写了密钥，联网搜索才会把查询发给 SerpApi。Tool 页面里填写的密钥保存在 `~/AgentWorkspace/.agent_state/secrets.json`（仅你本人可读），不在仓库里。数据库及其备份（`data/`）、工作区、日志（`.local-agent-run/`）和 `.env` 都已被 Git 忽略，请不要放进公开仓库。

## 许可证

[Apache License 2.0](LICENSE)
