# Documentation

## Using LocalAgentUI

- [Installation](INSTALLATION.md): requirements, first start, models, optional libraries
- [Configuration](CONFIGURATION.md): environment variables, budgets, logging, tool groups, files in and out, ZIP, images, language
- [Troubleshooting](TROUBLESHOOTING.md): common problems and how to diagnose them
- [Agent configuration](AGENT_CONFIGURATION.md): the built-in team, custom Agents, models and capabilities
- [Conversation history, context and memory](CONVERSATION_MEMORY.md)
- [Database file import](DATABASE_FILE_IMPORT.md)
- [Interface language standard](ui/UI_LANGUAGE_STANDARD.md)

## How it works

- [Architecture overview](architecture/README.md): parts, the three paths of a message, design rules, code map, current limits
- [Project execution](architecture/PROJECT_EXECUTION.md): project card, planner, Task contracts, background execution, checks, QA, delivery, Playbooks
- [Agents and tools](architecture/AGENTS_AND_TOOLS.md): Agents, the Specialist runtime, capabilities and tool groups, file scopes, the Python sandbox
- [Prompt architecture](architecture/PROMPT_ARCHITECTURE.md): layers, assembly profiles, versions, generation settings
- [Context and files](architecture/CONTEXT_AND_FILES.md): context of a call, readers and exporters, where everything lives
- [Database](architecture/DATABASE.md): migrations and tables by area
- [Structured logging](architecture/STRUCTURED_LOGGING.md)

## History

- [CHANGELOG](../CHANGELOG.md): every version, merged by feature
- [Release notes](releases/README.md): longer design notes for earlier major versions
- [Archive](releases/archive/): the full unmerged changelog up to 2.22.7 and [superseded design documents](releases/archive/superseded/README.md)

## Maintainers

- [Release procedure](GITHUB_RELEASE_CHECKLIST.md)

Where a document and the code differ, the code is right.
