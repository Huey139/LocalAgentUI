# Chat-first Project Initiation — V2.11.1.1

This patch makes the Project Initiation workflow testable from the normal Chat composer. Users do not need to call REST endpoints or paste JSON.

## Suggested conversation

1. Start a new Chat and write: `帮我启动一个新项目：销售趋势分析和下月 Revenue 预测。请先澄清必要信息，然后准备完整立项方案。`
2. Answer Main Agent's clarification questions.
3. Ask: `请根据我们确认的内容完成立项准备，包括 Business、Data、Technical Scope、Readiness、任务计划、资源分析和团队方案。先给我审核，不要直接立项。`
4. Main Agent creates/saves the Proposal and Initiation Package using chat tools. A Project Initiation card appears in the conversation.
5. Review the card. Click `提交完整立项方案，进入一次性审批` when ready.
6. Review the pending approval card. Click `确认完整方案并正式立项` to create the Project and immutable Baseline, or click `要求修改` and enter the requested changes.
7. After a change request, continue in the same Chat, e.g. `按刚才的意见修改 Data Scope，其他内容保持不变，然后重新生成立项方案给我审核。`

## Important behavior

- Business, Data and Technical Scope are reviewed together as one Project Initiation Package.
- Readiness evidence must be grounded. Unknown or blocked readiness cannot be submitted.
- The package card is built from persisted backend records, not from assistant-generated prose.
- Each card action validates a SHA-256 fingerprint of the exact package snapshot. A stale card cannot submit or approve a changed package.
- `要求修改` retains the submitted version and allows a new package version to be prepared.
- Project Initiation approval creates the Project and Baseline. It does not grant Execution Authorization.

## Chat quick start

The welcome screen includes a `项目立项` suggestion that inserts a starter prompt into the composer.
