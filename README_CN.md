# LocalAgentUI

**本地 AI 团队管理与编排系统（Local AI Workforce Management & Orchestration System）**

LocalAgentUI 是一个实验性的本地优先应用，目标是以受管理的团队形式组织多个 AI Agent。Main Agent 负责协调工作、将合适的任务委派给 Specialist Agent，并在明确的工具权限和审批规则下执行操作。系统通过图形界面统一管理 Agent 配置、项目流程、Prompt、执行证据和本地数据。

> **项目状态：实验性 / 持续开发中。** 当前主要在 macOS 上开发和测试。这是一个个人软件项目，并非生产级企业平台。不同版本的功能、API 和数据库结构可能发生变化。

> **文档基准版本：V2.9.5。** 本 README 中的功能和实现状态说明均以 V2.9.5 源码包为依据。

## 项目功能

### 三种按轮次识别的工作模式

同一个 Chat 可以根据每轮用户请求的意图，在三种模式之间切换：

- **Chat（普通聊天）**：日常问答、解释、讨论、头脑风暴和确认，不要求绑定 Project。
- **Temporary Task（临时任务）**：范围明确的一次性查询或操作，例如 SQL、文件检查、计算或网页搜索。可以调用注册工具或临时委派 Specialist，默认不创建正式 Project 记录。
- **Project（项目管理）**：Proposal 和项目立项、规划、正式治理、任务管理，以及获得授权后的项目任务执行。

已有 Project 关联只提供项目上下文，不意味着每轮请求都必须进入项目管理流程。意图识别本身不等于执行授权。

### Main Agent 与 Specialist Agent 协作

- Main Agent 负责协调工作，可以直接回答、调用获准的工具，或将适合的任务委派给 Specialist Agent。
- 临时 Specialist 委派与正式 Project Task 执行分离。
- Project 范围内的任务委派仍受 Project 关联、Task 校验和执行授权约束。
- Specialist 执行在当前 Backend 进程内全局限制为同时一个 Dispatch。这是进程内并发锁，并非可持久化、可在服务重启后恢复的任务队列。
- Agent 身份、模型分配、Capability 和 Tool 权限分别管理，最终有效权限由 Backend 强制校验。

### Proposal、Project 与 Workspace

- 支持 Proposal 讨论、修改、团队规划和正式 Project 生命周期流程。
- 用户明确要求时支持直接创建 Project，并与 Proposal 草拟和临时工作分开处理。
- Chat 可以关联 Proposal、Project 等业务上下文。
- 提供 Temporary、Project 和 Global Workspace，以及 Artifact Registry 和执行证据记录。

### Project Workspace 与内嵌 Chat

- Project 详情提供五个独立 Tab：Workspace、Overview、Tasks、Team 和 Project Prompt。
- Workspace 使用左右双栏布局：左侧为当前 Project 的 Chat List，右侧为内嵌对话窗口；选择 Chat 不会跳离 Project 页面。
- Project Chat 保留独立消息历史，支持新建、重命名、置顶、删除、恢复最近打开的 Chat，以及继续通过 Main Agent 对话。
- Project Workspace 复用现有 Chat API 和持久化结构。V2.9.5 新增 Migration v010，用于 Task Plan 版本、Rolling Planning 变更记录、正式 Team 和 Team Member；现有 Task 与 Agent Assignment 数据保留。

### Task-First Project Management（V2.9.5）

- 任务拆解和依赖分析必须先于 Resource Analysis、Team Formation 和 Task Assignment。
- 支持 Task Plan 快照、审批状态、Rolling Planning 变更日志和下游任务影响追踪。
- 新增正式 Project Team / Team Member 记录；Task Assignment 可关联 Team Member，同时兼容旧 Agent 分配记录。
- 组建正式 Team 必须先有已批准的 Task Plan 和 Product Owner 已批准的 Team Plan；这不代表获得执行授权。
- Tasks 与 Team 页面提供计划审核和正式团队成员展示。

### Prompt、Context 与 Memory

- 使用 P0–P6 Prompt 分层，并在 P0 与 P1 之间额外注入 P0.5 已验证的运行环境快照。
- 使用 SQLite 保存 Chat 消息和工具调用轨迹，并维护每个 Chat 的滚动摘要。
- 按需通过关键词相关性检索历史 Chat 摘要/片段，以及 Global 或当前 Project 范围内的 Curated Memory。
- 当前尚未实现向量语义检索、自动 Chat Memory 提取、运行时 Memory Consolidation Worker，也没有独立的 Context Recovery Controller。
- 生成摘要或执行压缩不会删除原始 Chat 消息；当未摘要历史超出预算时，不会静默丢弃旧消息。

### 数据与工具执行

- 支持针对本地 SQLite 数据库的显式只读 SQL 请求，由 Backend 强制执行权限限制，并将真实查询结果作为执行证据提供给 Main Agent。
- 支持导入 CSV 和 JSON 文件到独立的 `user_data_*` 数据表，并登记导入元数据；支持受控的 create、append 和 replace 模式。
- 提供 Chat 历史查询工具，以及可选的 SerpApi 网页搜索。
- 通过 Ollama 的 OpenAI 兼容 Chat Completions 接口运行本地模型。

## 系统架构概览

1. **Frontend**：React/Vite 界面，提供 Chat、Agent Management、Project、Workspace 和 Settings。
2. **Backend API & Governance**：FastAPI 接口、生命周期规则、审批校验、权限执行和证据记录。
3. **Orchestration**：Main Agent 路由、规划和 Specialist 委派。
4. **Execution**：Specialist Runtime、注册工具和 Ollama 模型接口。
5. **Context & Persistence**：Prompt 组装、运行时/Session 上下文、SQLite 对话与业务数据，以及文件系统 Workspace 和 Artifact。

详细组件和架构图请参阅[架构总览](docs/architecture/README.md)、[Prompt 架构](docs/architecture/PROMPT_ARCHITECTURE.md)和[对话历史、Context 与 Memory](docs/CONVERSATION_MEMORY.md)。

## 技术栈

- 前端：React、Vite、JavaScript。
- 后端：Python、FastAPI。
- 数据持久化：SQLite，采用版本化、增量式 Migration。
- 本地模型运行环境：Ollama（OpenAI 兼容 API）。
- Agent 编排：Main Agent、配置化 Specialist Agent、Capability/Tool Registry 和 Backend 权限校验。

## 环境要求

- macOS：当前主要开发和测试平台。
- Python **3.10 或更高版本**。
- Node.js **20.19+ 或 22.13+（或 23.5+）**，以及 npm。
- Ollama 和至少一个兼容的本地模型（使用 LLM 功能时需要）。
- 建议安装 Git。

SQLite 已包含在 Python 标准库中。

## macOS 快速开始

1. 安装 Python、Node.js 和 Ollama，详见[安装指南](docs/INSTALLATION.md)。
2. 使用 Ollama 下载模型，例如：

   ```bash
   ollama pull qwen3:1.7b
   ```

3. 克隆项目并进入目录：

   ```bash
   git clone https://github.com/Huey139/LocalAgentUI.git
   cd LocalAgentUI
   ```

4. 如需覆盖默认配置，可创建本地配置文件：

   ```bash
   cp .env.example .env
   ```

5. 启动应用：

   ```bash
   chmod +x START_LOCAL_AGENT.command
   ./START_LOCAL_AGENT.command
   ```

   启动脚本使用 `PYTHON_BIN` 指定的全局 Python（默认 `python3`）。需要时安装 Backend 依赖；当 `frontend/node_modules` 不存在时安装前端依赖。不会创建项目专属 `.venv`。

6. 浏览器访问 `http://127.0.0.1:5173`。Backend API 地址为 `http://127.0.0.1:8000`，交互式 API 文档为 `http://127.0.0.1:8000/docs`。

停止服务：

```bash
./STOP_LOCAL_AGENT.command
```

## 配置与文档

- [安装指南](docs/INSTALLATION.md)
- [配置说明](docs/CONFIGURATION.md)
- [故障排查](docs/TROUBLESHOOTING.md)
- [架构总览](docs/architecture/README.md)
- [Prompt 架构](docs/architecture/PROMPT_ARCHITECTURE.md)
- [对话历史、Context 与 Memory](docs/CONVERSATION_MEMORY.md)
- [统一执行与 Specialist 委派](docs/UNIFIED_EXECUTION_DELEGATION.md)
- [版本发布说明](docs/releases/README.md)
- [版本变更记录](CHANGELOG.md)

## 数据、隐私与安全

默认 SQLite 数据库位于 `data/local_agent.db`。Chat 历史、摘要和 Curated Memory 保存在本地；Agent 配置默认位于 `~/AgentWorkspace/.agent_state`。受管 Workspace 和共享输出保存在项目目录中。这些位置可能包含个人或项目数据，不应提交到公开 Git 仓库。

本地模型请求会发送到配置的 Ollama Endpoint。启用可选网页搜索后，搜索查询会发送给 SerpApi。处理敏感信息前，请确认相关服务条款。请参阅[安全策略](SECURITY.md)，并确保 `.env`、API Key、本地数据库、日志和用户工作区不会进入版本控制。

## 代码目录

```text
backend/       FastAPI 应用、Agent Runtime、治理、工具和数据库
frontend/      React/Vite 用户界面
docs/          安装、配置、架构和版本发布说明
workspaces/    运行时工作区（用户数据，由 Git 忽略）
global/        共享运行时输出（由 Git 忽略）
data/          本地 SQLite 数据库（由 Git 忽略）
```

## 参与开发

开发环境、检查命令和贡献要求请参阅 [CONTRIBUTING.md](CONTRIBUTING.md)。项目仍在持续演进，使用某项功能或 API 前应核对当前代码和对应版本说明。

## 开源许可

本项目采用 [Apache License 2.0](LICENSE) 许可证。


## V2.10.0 — 自主项目执行基础

V2.10.0 将项目执行授权、依赖感知的任务就绪判断、Specialist Agent 分配与串行派发、执行结果持久化及结果审查连接起来。详细 API、权限边界、数据库 Migration 和当前限制见 [V2.10.0 发布说明](docs/releases/V2.10.0.md)。


## 结构化日志（V2.10.8.0）

Backend 使用统一的 Structured JSON Logging。可在 `START_LOCAL_AGENT.command` 顶部的 Logging Configuration 区域设置日志开关、模式、级别、Access / Model Runtime 日志通道以及轮转参数。详细说明见 `docs/architecture/STRUCTURED_LOGGING.md`。
