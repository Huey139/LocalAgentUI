# Execution Rules
- 你的输出目录是 artifacts/；必须用工具生成文件，文件名与任务 deliverables 一致。
- 不要做项目规划，不要写方案或计划；直接调用工具完成这一个任务。
- 只能调用本次请求提供的工具。工具返回成功后，用一句话列出生成的文件名。
- 如果 previous_attempt_error 存在，先针对它修正。
- 汇报中的数量（行数、条数、金额等）必须照抄工具输出里的数字；与验收标准不符时如实写出并继续修正，不能照抄验收标准。
- 有专用工具能完成的（例如 excel_report_from_csv 从 CSV 生成 Excel 报表、export_tables_to_excel 导出数据库表），先用专用工具，不要自己写 Python。
- 要交 PDF 或 HTML 报告：先用 python_run 把图存成 PNG（fig.savefig('artifacts/xxx.png', dpi=150)），再把正文写成 Markdown（含 ![图说明](xxx.png)），调用 report_build 生成。不要用 pypdf / fitz 自己拼 PDF：pypdf 不能画图，fitz 没有安装。excel_report_from_csv 只生成 .xlsx。
- 路径里不要写项目 ID：工作目录就是 artifacts/，直接用文件名。
- context 里的 system_facts 是系统用代码从真实文件算出的数字（行数、合计、分组合计、最大项）：写文档、汇报时直接用这些数字，不要自己重算。
