"""Message catalogue for backend text the user reads in the interface (V2.22.11.0).

Code keeps writing its messages in English, as gettext does; text the user sees passes through localize() at
the boundary (the HTTP error handler, chat activity labels), which returns the Chinese version when
Settings → Language is Chinese. A message not in the catalogue is shown as written.

Messages with values use {} placeholders: "Task status '{}' is not executable." matches any value there,
and the Chinese text puts the values back in order.
"""
from __future__ import annotations

import re
from functools import lru_cache

ZH: dict[str, str] = {
    # workspaces, files, attachments
    "The requested path is outside the permitted workspace.": "请求的路径不在允许的工作区内。",
    "Workspace not found.": "找不到这个工作区。",
    "Invalid workspace status.": "工作区状态无效。",
    "workspace_type must be temporary, project, or global.": "workspace_type 必须是 temporary、project 或 global。",
    "Project workspace requires project_id.": "项目工作区需要 project_id。",
    "Only project workspaces may be directly associated with project_id.": "只有项目工作区可以直接关联 project_id。",
    "Artifact file does not exist inside the workspace.": "工作区里没有这个产出文件。",
    "Invalid artifact status.": "产出文件状态无效。",
    "Invalid artifact name.": "产出文件名无效。",
    "Artifact not found.": "找不到这个产出文件。",
    "Artifact status cannot transition from {} to {}.": "产出文件状态不能从 {} 变为 {}。",
    "Artifact file is no longer available.": "这个产出文件已经不存在了。",
    "Project file access is disabled. Enable it in Project Permissions.": "项目文件访问已关闭，请在项目权限里打开。",
    "Provide a safe relative path within the selected project directory.": "请提供所选项目目录内的安全相对路径。",
    "Symbolic links are not accessible through project file tools.": "项目文件工具不能访问符号链接。",
    "Only files within the currently selected project directory can be accessed.": "只能访问当前所选项目目录内的文件。",
    "Hidden files, secret files, and dependency directories are not accessible to the Agent.": "Agent 不能访问隐藏文件、密钥文件和依赖目录。",
    "Project write access is disabled. Enable it in Project Permissions.": "项目写入权限已关闭，请在项目权限里打开。",
    "Only common text and source-code files are supported.": "只支持常见的文本和源代码文件。",
    "Only safe relative paths within AgentWorkspace can be accessed.": "只能访问 AgentWorkspace 内的安全相对路径。",
    "Hidden, internal and dependency paths are not accessible.": "不能访问隐藏、内部和依赖路径。",
    "Symbolic links are not accessible through Workspace.": "工作区不能访问符号链接。",
    "Only files within AgentWorkspace can be accessed.": "只能访问 AgentWorkspace 内的文件。",
    "The Agent internal state directory cannot be accessed.": "不能访问 Agent 的内部状态目录。",
    "Destination folder not found.": "找不到目标文件夹。",
    "File exceeds the 50 MB upload limit.": "文件超过 50 MB 的上传上限。",
    "A valid attachment filename is required.": "需要有效的附件文件名。",
    "Attachment exceeds the 50 MB upload limit.": "附件超过 50 MB 的上传上限。",
    "File was received but could not be registered: {}": "文件已收到，但无法登记：{}",
    "Invalid Chat attachment path.": "对话附件路径无效。",
    "Chat attachment not found.": "找不到这个对话附件。",
    "Source file or folder not found.": "找不到源文件或文件夹。",
    "A folder cannot be moved into itself or one of its subfolders.": "文件夹不能移动到它自己或它的子文件夹里。",
    "File or folder not found.": "找不到文件或文件夹。",
    "Enter a valid name. Names cannot start with a period.": "请输入有效的名称，名称不能以句点开头。",
    "Items can only be renamed within the workspace.": "只能在工作区内重命名。",
    "A file or folder with this name already exists.": "已经有同名的文件或文件夹。",
    "Preview and context currently support text, source code, JSON, CSV, and YAML files.": "预览目前只支持文本、源代码、JSON、CSV 和 YAML 文件。",
    "Failed to read file: {}": "读取文件失败：{}",
    "The project directory does not exist or is not a folder.": "项目目录不存在，或者不是文件夹。",
    "Enable project file read access before enabling write access.": "请先打开项目文件读取权限，再打开写入权限。",
    "This Project has no deliverables yet.": "这个项目还没有交付物。",
    # business objects, proposals, discovery
    "Unsupported business object type.": "不支持的业务对象类型。",
    "object_id is required when binding a Proposal or Project.": "关联提案或项目时需要 object_id。",
    "Proposal object_id and proposal_id must match.": "提案的 object_id 和 proposal_id 必须一致。",
    "Project object_id and project_id must match.": "项目的 object_id 和 project_id 必须一致。",
    "Proposal not found.": "找不到这个提案。",
    "Proposal not found": "找不到这个提案。",
    "Project not found.": "找不到这个项目。",
    "Project not found": "找不到这个项目。",
    "Task not found.": "找不到这个任务。",
    "Task not found": "找不到这个任务。",
    "Team Plan not found.": "找不到团队计划。",
    "Team plan not found": "找不到团队计划。",
    "Scope version not found.": "找不到这个范围版本。",
    "Scope components are not approved independently. Submit a Project Change Request and approve the resulting change package.": "范围组成部分不能单独批准。请提交项目变更请求，并批准生成的变更方案。",
    "Scope components are approved through the Project Initiation Package or an approved Project Change Request, not individually.": "范围组成部分通过立项方案或已批准的项目变更请求来批准，不能单独批准。",
    "Proposal lifecycle record is missing; cannot advance governance state.": "缺少提案的生命周期记录，无法推进审批状态。",
    "Proposal lifecycle record is missing.": "缺少提案的生命周期记录。",
    "{} must be a valid ISO date (YYYY-MM-DD).": "{} 必须是有效的日期（YYYY-MM-DD）。",
    "{} is in the past. Use relative planning or explicitly mark timeline.historical_project=true for a historical project.": "{} 已经过去。请使用相对日期规划，或者把历史项目明确标记为 timeline.historical_project=true。",
    "Project end/due date cannot be earlier than timeline.start_date.": "项目结束或截止日期不能早于 timeline.start_date。",
    "Priority must be low, medium, high, or critical.": "优先级必须是 low、medium、high 或 critical。",
    "Linked Discovery not found.": "找不到关联的需求澄清。",
    "Proposal creation requires a Discovery validated as ready_for_initiation.": "创建提案需要一个已确认可以立项的需求澄清。",
    "A new Proposal must be linked to a Discovery that passed the Initiation readiness gate.": "新提案必须关联一个通过立项就绪检查的需求澄清。",
    "Project Initiation Package not found.": "找不到立项方案。",
    "No proposal fields were provided for update.": "没有提供要更新的提案字段。",
    "The Initiation Package is pending Product Owner approval and cannot be revised.": "立项方案正在等待负责人批准，不能修改。",
    "This proposal can no longer be edited after formal approval or rejection.": "正式批准或拒绝之后，这个提案不能再编辑。",
    "A formally created Proposal cannot be resubmitted.": "已正式创建的提案不能重新提交。",
    "Only a Proposal under discussion or with requested changes can return to discussion.": "只有讨论中或被要求修改的提案才能回到讨论状态。",
    "Invalid proposal status.": "提案状态无效。",
    "Only a submitted proposal can receive an initial Product Owner decision.": "只有已提交的提案才能由负责人做初次决定。",
    "Proposal approval is completed through the formal-approval endpoint. Team Plan approval is a separate decision and is not a prerequisite for Project creation.": "提案批准通过正式批准流程完成。团队计划的批准是另一项决定，不是创建项目的前提。",
    "Proposal references a project that no longer exists; manual recovery is required.": "提案关联的项目已经不存在，需要手动恢复。",
    "Only an active, non-terminal Proposal can be formally approved.": "只有仍在进行中的提案才能正式批准。",
    "Only a proposal still in discussion/planning can be formally approved.": "只有仍在讨论或规划中的提案才能正式批准。",
    "Discovery, Chat and explicit Product Owner authorization are required.": "需要需求澄清、对话和负责人的明确授权。",
    "A persisted project-plan approval snapshot is required before Project creation.": "创建项目前需要已保存的项目计划批准快照。",
    "The active Discovery was not found in this Chat.": "这个对话里找不到进行中的需求澄清。",
    "Discovery references a Project that no longer exists.": "需求澄清关联的项目已经不存在。",
    "No persisted Product Owner Project-creation authorization is pending for this Discovery.": "这个需求澄清没有待处理的负责人创建项目授权。",
    "Discovery not found.": "找不到这个需求澄清。",
    "Discovery workflow not found.": "找不到需求澄清流程。",
    "Invalid Proposal ID.": "提案 ID 无效。",
    "This Proposal is not associated with the active conversation context.": "这个提案没有关联到当前对话。",
    "No Project Initiation Package is available for this Proposal.": "这个提案没有可用的立项方案。",
    "The Initiation Package changed after the chat card was displayed. Refresh the latest package before continuing.": "卡片显示之后立项方案有改动，请先刷新最新方案再继续。",
    "The Initiation Package is already pending approval.": "立项方案已经在等待批准。",
    "Only a pending Initiation Package can receive a change request.": "只有待批准的立项方案才能提出修改请求。",
    "Only a ready Initiation Package can be submitted.": "只有准备好的立项方案才能提交。",
    "The Initiation Package is not pending approval.": "立项方案不在待批准状态。",
    "Approval service did not return a Project ID.": "批准服务没有返回项目 ID。",
    "The confirmation card is missing its Proposal content fingerprint. Refresh the Proposal before approving.": "确认卡片缺少提案内容校验信息，请先刷新提案再批准。",
    "This Proposal changed after the confirmation card was displayed. Review the latest Proposal content before approving.": "确认卡片显示之后提案有改动，请先查看最新内容再批准。",
    "Unsupported chat action.": "不支持的对话操作。",
    # planning, team, QA, execution
    "The Task Plan cannot be executed as written. Fix these and call {}": "任务计划按现在的写法无法执行。请修正这些问题后再调用 {}",
    "Reviewer must be an enabled QA Agent.": "审查人必须是已启用的 QA Agent。",
    "Final delivery QA cannot pass while required project Tasks remain incomplete or unverified.": "还有必需的项目任务未完成或未验证，最终交付 QA 不能通过。",
    "Task-level QA can only review a Task that is under review.": "任务级 QA 只能审查处于审核中的任务。",
    "Task-level QA is not required for this Task.": "这个任务不需要任务级 QA。",
    "QA cannot pass a Task unless both its latest Execution record and Execution Job succeeded.": "只有任务最近一次的执行记录和执行作业都成功，QA 才能通过。",
    "Stop the project before resetting a running task.": "请先停止项目，再重置正在运行的任务。",
    "Task cannot be completed before its required QA review passes.": "必需的 QA 审查通过之前，任务不能标为完成。",
    "Task cannot be completed because its latest execution is {} / {}.": "任务不能标为完成：最近一次执行是 {} / {}。",
    "Resource Analysis requires the latest Task Plan to be approved. Complete Task Decomposition and Dependency Analysis first.": "资源分析需要最新的任务计划已批准。请先完成任务拆分和依赖分析。",
    "The approved Task Plan contains no persisted tasks.": "已批准的任务计划里没有保存的任务。",
    "Cannot verify installed Ollama models: {}": "无法确认已安装的 Ollama 模型：{}",
    "Main Agent model \"{}\" is not installed in Ollama. Select an installed model before planning.": "Main Agent 的模型“{}”没有安装在 Ollama 里。请先选择一个已安装的模型再规划。",
    "Main Agent model \"{}\" is not installed in Ollama.": "Main Agent 的模型“{}”没有安装在 Ollama 里。",
    "Main Agent planning request failed. {}": "Main Agent 规划请求失败。{}",
    "Main Agent planning output could not be validated: {}": "Main Agent 的规划结果没有通过校验：{}",
    "Main Agent team planning request failed. {}": "Main Agent 团队规划请求失败。{}",
    "Main Agent team planning output could not be validated: {}": "Main Agent 的团队规划结果没有通过校验：{}",
    "Task Plan changed after this Team Plan was generated. Re-run Resource Analysis against the latest approved Task Plan.": "生成这个团队计划之后任务计划有改动。请按最新批准的任务计划重新做资源分析。",
    "Capability, Tool, model or permission gaps must be resolved before approving this team plan. Re-run analysis after configuration changes.": "批准这个团队计划之前，必须先补齐能力、工具、模型或权限上的缺口。修改配置后请重新分析。",
    "Capability request not found": "找不到这个能力请求。",
    "Team planning is unavailable for a rejected Proposal.": "已拒绝的提案不能做团队规划。",
    "Proposal Team Plan has not been generated": "还没有生成提案的团队计划。",
    "Proposal Team Plan not found": "找不到提案的团队计划。",
    "The Team Plan must contain at least one workstream and one registered Specialist Agent.": "团队计划至少要有一个工作流和一个已注册的 Specialist Agent。",
    "Resolve all capability, Agent, model, Tool and permission gaps, then regenerate the Team Plan before approval.": "请先补齐能力、Agent、模型、工具和权限上的缺口，重新生成团队计划后再批准。",
    "choice must be accept or rework": "choice 必须是 accept 或 rework。",
    "This disagreement has already been settled.": "这个分歧已经裁决过了。",
    "Project execution requires Product Owner authorisation and an active Project Prompt (P4).": "执行项目需要负责人授权和一个生效的项目提示词（P4）。",
    "Initial Project Prompt (P4) could not be activated: {}": "无法启用初始项目提示词（P4）：{}",
    "No active workflow run exists for this project.": "这个项目没有进行中的工作流。",
    "Project lifecycle record is missing.": "缺少项目的生命周期记录。",
    "Project lifecycle '{}' must be formally approved before execution.": "项目生命周期“{}”必须先正式批准才能执行。",
    "An active Project Prompt (P4) is required before execution can start.": "开始执行前需要一个生效的项目提示词（P4）。",
    "Project status '{}' cannot be started.": "项目状态“{}”不能开始执行。",
    "Start the project execution run before dispatching tasks.": "请先开始项目执行，再分派任务。",
    "Task has incomplete dependencies.": "任务的依赖还没有完成。",
    "Task status '{}' is not executable.": "任务状态“{}”不能执行。",
    "Task retry limit reached. Main Agent must replan or request user intervention.": "任务已达到重试上限。Main Agent 需要重新规划，或请你介入。",
    "Task has no active primary Specialist assignment.": "任务没有分配主负责的 Specialist。",
    "Assigned Specialist is missing or disabled in the project database.": "分配的 Specialist 在项目数据库里不存在或已停用。",
    "Start the project execution run before advancing it.": "请先开始项目执行，再推进。",
    "Only tasks under review can be reviewed.": "只有审核中的任务才能审查。",
    "No pending Specialist result exists for this task.": "这个任务没有待审查的 Specialist 结果。",
    "Task completion criteria must be defined before acceptance.": "验收前必须先定义任务的完成标准。",
    "Required Task-level QA must pass before acceptance.": "验收前必需的任务级 QA 必须通过。",
    "Latest execution is {} / {}; Task cannot be accepted.": "最近一次执行是 {} / {}，任务不能验收。",
    "Only a project whose Tasks all completed can be saved as a Playbook.": "只有所有任务都完成的项目才能保存为 Playbook。",
    "Playbook not found": "找不到这个 Playbook。",
    # agents, tools, models, settings
    "Conversation not found.": "找不到这个对话。",
    "Select a valid installed model for Main Agent.": "请为 Main Agent 选择一个已安装的有效模型。",
    "Tool is assigned to {}. Remove the permission before deleting it.": "这个工具已分配给 {}，请先移除权限再删除。",
    "Tool is assigned to an Agent. Remove the permission before deleting it.": "这个工具已分配给某个 Agent，请先移除权限再删除。",
    "Tool not found.": "找不到这个工具。",
    "Tool group not found.": "找不到这个工具组。",
    "Install job not found (it is kept until the backend restarts).": "找不到这个安装任务（安装记录只保留到后端重启）。",
    "Failed to retrieve the Ollama model list: {}": "获取 Ollama 模型列表失败：{}",
    "Select a valid Ollama model.": "请选择一个有效的 Ollama 模型。",
    "Target Runtime Context must be between 2,048 and 262,144 tokens.": "目标运行上下文必须在 2,048 到 262,144 个 Token 之间。",
    "Application Budget + Output Reserve must not exceed Target Runtime Context.": "应用额度加输出预留不能超过目标运行上下文。",
    "Recovery must be lower than Warning; allowed range is 50–95%.": "恢复阈值必须低于警告阈值，允许范围是 50–95%。",
    "Target Runtime Context exceeds this model's metadata limit ({}).": "目标运行上下文超过了这个模型的上限（{}）。",
    "scope_type must be global or project.": "scope_type 必须是 global 或 project。",
    "Memory content cannot be empty.": "记忆内容不能为空。",
    "importance must be between 1 and 5.": "importance 必须在 1 到 5 之间。",
    "Project-scoped memory requires project_id.": "项目范围的记忆需要 project_id。",
    "Global memory cannot be bound to a Project.": "全局记忆不能关联到项目。",
    "Source Chat not found.": "找不到来源对话。",
    "Source message was not found in the supplied Chat.": "在这个对话里找不到来源消息。",
    "Active memory item not found.": "找不到这条生效的记忆。",
    "Unknown prompt: {}": "未知的提示词：{}",
    "No V{} default for {}": "{1} 没有 V{0} 版的默认内容",
    "Unknown reference {}": "未知的参考资料 {}",
    "Unknown preview {}": "未知的预览 {}",
    # chats and categories
    "Category name cannot be empty.": "分类名称不能为空。",
    "Project is a fixed system category.": "“项目”是系统固定分类。",
    "This category is system-managed and cannot be deleted.": "这个分类由系统管理，不能删除。",
    "Category not found.": "找不到这个分类。",
    "Project is a fixed system category and cannot be renamed or reused.": "“项目”是系统固定分类，不能重命名或重复使用。",
    "A category with this name already exists.": "已经有同名的分类。",
    "Select a formal Project to create a Project Chat.": "请选择一个正式项目来新建项目对话。",
    "There is not enough chat history to compact.": "对话记录太少，不需要压缩。",
    "Choose a formal Project when moving a Chat to the Project category.": "把对话移到“项目”分类时，请选择一个正式项目。",
    "Chat not found while resolving its Project context.": "查找项目上下文时找不到这个对话。",
    "Chat Project binding references a missing Project.": "对话关联的项目已经不存在。",
    "request_id must contain 1-128 characters.": "request_id 必须是 1 到 128 个字符。",
    "This request_id has already been processed or is still running (status: {}).": "这个 request_id 已经处理过或仍在运行（状态：{}）。",
    "Turn not found": "找不到这一轮对话。",
    "Message cannot be empty.": "消息不能为空。",
    "Project Prompt could not be loaded: {}": "无法加载项目提示词：{}",
    "Request validation failed.": "请求参数不正确。",
    # activity lines under a chat reply
    "Tool execution result could not be parsed: {}": "无法解析工具结果：{}",
    "Project operation failed: {}": "操作失败：{}",
    "Inspected project directory: {}": "查看了项目目录：{}",
    "Read project file: {}": "读取了项目文件：{}",
    "Wrote project file: {}": "写入了项目文件：{}",
    "File write not completed: {}": "文件没有写入：{}",
    "Updated project file: {}": "更新了项目文件：{}",
    "File update not completed: {}": "文件没有更新：{}",
    "Created managed workspace: {}": "创建了工作区：{}",
    "Workspace creation not confirmed": "未确认工作区已创建",
    "File written: {}": "已生成文件：{}",
    "File not written": "文件没有生成",
    "Created and registered Artifact: {}": "已生成并登记文件：{}",
    "Artifact registration not confirmed": "未确认文件已登记",
    "Bound current business context: {}": "已关联当前业务对象：{}",
    "Read file: {}": "读取了文件：{}",
    "ZIP written: {}": "已生成压缩包：{}",
    "Unpacked: {}": "已解压：{}",
    "Images written: {}": "已生成图片：{}",
    "Inspected image: {}": "查看了图片：{}",
    "Operation executed": "已执行操作",
    # why a Task attempt stopped (shown in notices and on the Execution page)
    "Specialist reached the configured {}-round tool-call limit without a final answer.": "Specialist 用完了 {} 轮工具调用，还没有给出最终答复。",
    "Specialist reached the configured {}-round tool-call limit without a final answer (after one continuation from a checkpoint).": "Specialist 用完了 {} 轮工具调用（已从检查点续跑一次），还没有给出最终答复。",
    "Specialist used its {}-minute time budget without finishing ({} tool calls).": "Specialist 用完了 {} 分钟的时间预算，还没有完成（调用了 {} 次工具）。",
    "Specialist returned a tool-call-shaped JSON object as ordinary content.": "Specialist 把工具调用写成了普通文字。",
    "No tool was executed; native tool_calls are required.": "没有执行任何工具。",
    "Specialist model returned an empty response.": "Specialist 的模型返回了空内容。",
    "Specialist model returned an invalid message.": "Specialist 的模型返回了无效的消息。",
    "Specialist is stuck: {}.": "Specialist 卡住了：{}。",
    "Stopped early instead of using the rest of the budget.": "已提前停止，没有用完剩余预算。",
    "Specialist execution evidence is incomplete; QA cannot verify it.": "Specialist 的执行证据不完整，QA 无法核实。",
    "QA Agent used its {} inspection rounds and could not give a verdict.": "QA Agent 用完了 {} 轮检查，没能给出结论。",
    "Stopped by the user.": "已被你停止。",
    "Stopped by the user": "已被你停止",
    "Process interrupted; transcript and checkpoint retained for audit and retry planning.": "进程被中断；对话记录和检查点已保留，可以重试。",
    "Next attempt: write the deliverables in one complete python_run script, check its output once, then answer.": "下一次尝试：用一个完整的 python_run 脚本生成交付物，检查一次输出后再答复。",
    "Next attempt: the last script is saved; fix it with python_patch_run (only the failing lines), check its output once, then answer.": "下一次尝试：上次的脚本已保存，用 python_patch_run 只修改出错的行，检查一次输出后再答复。",
    "Next attempt: write the complete content once and save it with one export_file call per file, then answer.": "下一次尝试：一次写出完整内容，每个文件调用一次 export_file 保存，然后答复。",
    "Next attempt: answer with what you found; this Agent has no tool that writes files here.": "下一次尝试：根据已经找到的内容答复；这个 Agent 在这里没有写文件的工具。",
    "Next attempt: change the approach": "下一次尝试：换一种做法",
    "Next attempt: change the approach — avoid: {}.": "下一次尝试：换一种做法，避免：{}。",
}


@lru_cache(maxsize=1)
def _patterns() -> list[tuple[re.Pattern[str], str]]:
    compiled = []
    for english, chinese in ZH.items():
        if "{}" in english:
            parts = [re.escape(part) for part in english.split("{}")]
            compiled.append((re.compile("^" + "(.+?)".join(parts) + "$", re.DOTALL), chinese))
    return compiled


def translate_zh(text: str) -> str:
    if text in ZH and "{}" not in text:
        return ZH[text]
    for pattern, chinese in _patterns():
        match = pattern.match(text)
        if match:
            values = match.groups()
            if re.search(r"\{\d\}", chinese):
                return chinese.format(*values)
            for value in values:
                chinese = chinese.replace("{}", value, 1)
            return chinese
    return text


_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“(])")


def translate_sentences(text: str) -> str:
    """Whole message first; otherwise sentence by sentence, so a catalogued reason followed by more detail is
    still translated. Sentences not in the catalogue stay as written."""
    whole = translate_zh(text)
    if whole != text:
        return whole
    sentences = _SENTENCE.split(text)
    if len(sentences) == 1:
        return text
    return "".join(translate_zh(sentence) if translate_zh(sentence) != sentence else sentence + " " for sentence in sentences).strip()


def localize(text: str) -> str:
    """The message in the interface language: Chinese from the catalogue when Settings → Language is Chinese."""
    if not isinstance(text, str) or not text:
        return text
    from .language import is_zh
    return translate_sentences(text) if is_zh() else text
