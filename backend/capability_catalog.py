from __future__ import annotations

from typing import Any, Iterable


# A Capability says what an Agent may do; the tool groups behind it say how.
# Capability IDs are stable identifiers. ``grants_tools`` holds the runtime
# permission aliases consumed by AgentRuntime (``workspace_modify`` opens the
# file-writing tools). A Capability's status is computed from its tool groups
# (see backend/tools/catalog.py), so it is never hand-written here.
_CAPABILITIES: list[dict[str, Any]] = [
    {
        "capability_id": "workspace_file_management",
        "name": "Workspace File Management", "name_zh": "文件管理",
        "category": "Core",
        "description": "Create, write, copy, move and rename files within the authorised workspace. Delete remains unavailable to Specialists.",
        "description_zh": "在授权的工作区里创建、写入、复制、移动和改名文件。Specialist 不能删除文件。",
        "tool_groups": ["file_write", "file_export", "archive"],
        "risk_level": "medium",
        "scope": "Specialist Agent; authorised workspace only",
    },
    {
        "capability_id": "data_analysis",
        "name": "Data Analysis", "name_zh": "数据分析",
        "category": "Core",
        "description": "Inspect datasets and perform read-only analysis using the authorised local data context.",
        "description_zh": "检查数据集，在授权的本地数据上做只读分析。",
        "tool_groups": ["database_query"],
        "risk_level": "low",
        "scope": "Specialist Agent; read-only data access",
    },
    {
        "capability_id": "database_modification",
        "name": "Database Modification", "name_zh": "数据库修改",
        "category": "Controlled",
        "description": "Modify local SQLite records or schema. Grant only when a Specialist has a specific approved need.",
        "description_zh": "修改本地 SQLite 的记录或表结构。只在 Specialist 有明确需要时分配。",
        "tool_groups": ["database_modify"],
        "risk_level": "high",
        "scope": "Specialist Agent; explicit assignment required",
    },
    {
        "capability_id": "excel_processing",
        "name": "Excel Processing", "name_zh": "Excel 处理",
        "category": "Core",
        "description": "Create and inspect project-scoped Excel workbooks using the validated workbook executor.",
        "description_zh": "用经过校验的执行器创建和检查项目里的 Excel 工作簿。",
        "tool_groups": ["excel", "file_export", "archive"],
        "risk_level": "low",
        "scope": "Specialist Agent; project workspace",
    },
    {
        "capability_id": "python_execution",
        "name": "Python Execution", "name_zh": "Python 执行",
        "category": "Optional",
        "description": "Run model-written Python scripts with the Project's artifacts directory as working directory (60s timeout). Not a full sandbox: code runs with the backend user's OS permissions.",
        "description_zh": "在项目的 artifacts 目录里运行模型写的 Python 脚本（超时 60 秒）。不是完整的沙箱：代码以后端用户的系统权限运行。",
        "tool_groups": ["python", "file_export", "archive"],
        "risk_level": "high",
        "scope": "Specialist Agent; project artifacts directory as working directory; local single-user use only",
    },
    {
        "capability_id": "quality_assurance",
        "name": "Quality Assurance", "name_zh": "质量检查",
        "category": "Core",
        "description": "Inspect project deliverables and verify task completion evidence. Excel workbook inspection is available.",
        "description_zh": "检查项目交付物，核实任务完成的证据。可以检查 Excel 工作簿。",
        "tool_groups": ["excel"],
        # Inspection only: QA never creates workbooks.
        "grants_tools": ["excel_inspect_workbook"],
        "risk_level": "low",
        "scope": "Specialist Agent; read-only project artifact inspection",
    },
    {
        "capability_id": "web_search",
        "name": "Web Search", "name_zh": "网页搜索",
        "category": "Optional",
        "description": "Search the public web through the search service configured on the Tool page, for current information.",
        "description_zh": "通过 Tool 页面配置的搜索服务搜索公开网页，查实时信息。",
        "tool_groups": ["web_search"],
        "risk_level": "medium",
        "scope": "Main Agent and assigned Specialists; queries leave this computer",
    },
    {
        "capability_id": "pdf_processing",
        "name": "PDF Processing", "name_zh": "PDF 处理",
        "category": "Optional",
        "description": "Read, parse and extract structured content from PDF files.",
        "description_zh": "读取、解析 PDF，提取结构化内容。",
        "tool_groups": ["pdf"],
        "risk_level": "low",
        "scope": "Every Agent that can read files (pdf_read_text, pdf_extract_tables)",
    },
    {
        "capability_id": "ocr",
        "name": "OCR", "name_zh": "OCR",
        "category": "Optional",
        "description": "Extract text from images and scanned documents, and describe what an image shows.",
        "description_zh": "识别图片和扫描件里的文字，并说出图片里是什么。",
        "tool_groups": ["ocr"],
        "risk_level": "low",
        "scope": "Agents that read images or scans (ocr_extract_text, image_describe)",
    },
    {
        "capability_id": "image_processing",
        "name": "Image Processing", "name_zh": "图片处理",
        "category": "Optional",
        "description": "Inspect image files and convert, resize or compress them (PNG, JPEG, WebP, TIFF, BMP, GIF; reads HEIC).",
        "description_zh": "查看图片文件信息，转换格式、缩小尺寸或压缩（PNG、JPEG、WebP、TIFF、BMP、GIF；可读 HEIC）。",
        "tool_groups": ["image"],
        "risk_level": "low",
        "scope": "Specialist Agent; Chat workspace or Project artifacts directory",
    },
    {
        "capability_id": "archive_management",
        "name": "Archive Management", "name_zh": "压缩包管理",
        "category": "Optional",
        "description": "Unpack ZIP archives safely and pack files into a ZIP for download. Also included in File management, Excel processing and Python execution.",
        "description_zh": "安全解压 ZIP，把文件打包成 ZIP 供下载。文件管理、Excel 处理和 Python 执行也包含它。",
        "tool_groups": ["archive"],
        "risk_level": "medium",
        "scope": "Specialist Agent; Chat workspace or Project artifacts directory",
    },
]

# Older IDs whose tools were identical to another Capability. They keep working
# (stored Agents, planner output) and resolve to the Capability they merged into.
CAPABILITY_ALIASES: dict[str, str] = {
    "data_cleaning": "workspace_file_management",
    "data_export": "workspace_file_management",
}


def canonical_capability(capability_id: str) -> str:
    value = str(capability_id or "").strip()
    return CAPABILITY_ALIASES.get(value, value)


def normalize_capabilities(capabilities: Iterable[str]) -> list[str]:
    result: list[str] = []
    for value in capabilities or ():
        canonical = canonical_capability(value)
        if canonical and canonical not in result:
            result.append(canonical)
    return result


def _group_manifest(group_id: str) -> dict[str, Any]:
    from .tools import catalog
    return catalog.manifest(group_id) or {}


def _grants(item: dict[str, Any]) -> list[str]:
    if "grants_tools" in item:
        return list(item["grants_tools"])
    grants: list[str] = []
    for group_id in item.get("tool_groups", []):
        for permission in _group_manifest(group_id).get("permissions") or []:
            if permission not in grants:
                grants.append(permission)
    return grants


def _status(item: dict[str, Any]) -> tuple[str, list[str]]:
    from .tools import catalog
    statuses: list[str] = []
    problems: list[str] = []
    for group_id in item.get("tool_groups", []):
        try:
            status, group_problems = catalog.group_status(group_id)
        except KeyError:
            status, group_problems = "planned", []
        statuses.append(status)
        problems.extend(group_problems)
    for status in ("planned", "disabled", "needs_setup"):
        if status in statuses:
            return status, problems
    return "available", []


def list_system_capabilities() -> list[dict[str, Any]]:
    result = []
    for item in _CAPABILITIES:
        status, problems = _status(item)
        result.append(dict(
            item,
            tool_groups=list(item.get("tool_groups", [])),
            grants_tools=_grants(item) if status != "planned" else [],
            status=status,
            problems=problems,
            available=status == "available",
            assignable=status != "planned",
        ))
    return result


def get_assignable_capability_ids() -> set[str]:
    ids = {item["capability_id"] for item in list_system_capabilities() if item["assignable"]}
    return ids | {alias for alias, target in CAPABILITY_ALIASES.items() if target in ids}


def resolve_agent_tool_permissions(
    capabilities: Iterable[str] = (),
    direct_tools: Iterable[str] = (),
    denied_tools: Iterable[str] = (),
) -> dict[str, list[str]]:
    from .tools import catalog
    by_id = {item["capability_id"]: item for item in list_system_capabilities()}
    inherited: set[str] = set()
    for capability_id in normalize_capabilities(capabilities):
        item = by_id.get(capability_id)
        if item and item["assignable"]:
            inherited.update(item["grants_tools"])
    direct = {str(name) for name in direct_tools if str(name)}
    denied = {str(name) for name in denied_tools if str(name)}
    # A tool whose group is disabled, missing setup or planned is never offered.
    unavailable = catalog.blocked_permissions()
    effective = (inherited | direct) - denied - unavailable
    return {
        "inherited_tools": sorted(inherited - denied),
        "direct_tools": sorted(direct - denied),
        "denied_tools": sorted(denied),
        "unavailable_tools": sorted((inherited | direct) & unavailable - denied),
        "effective_tools": sorted(effective),
    }
