# Roadmap

LocalAgentUI is an experimental, local-first project. This lists what is planned next, in rough order; it is not a commitment.

## Where it stands (2.22.12)

Chat with a Main Agent that answers, delegates to Specialists or turns a request into a project; projects planned step by step into Task contracts, run in the background, checked and reviewed by QA; files read and written in the common formats, ZIP, OCR and images; the interface and the model's words in Chinese or English. All on Ollama, all on one Mac. See the [architecture overview](docs/architecture/README.md).

## Next

**Reliability of projects.** In real runs about four in ten Task attempts fail and most runs pause at least once. The main causes are known: Tasks that need more tool rounds than they get, Ollama dropping the connection when memory runs short, and small models returning empty or malformed tool calls. Planned:

- size Tasks against the model in use, and split a Task that keeps running out of rounds instead of retrying it;
- retry a dropped Ollama call automatically, with back-off, before counting an attempt as failed;
- repair or re-ask for a malformed tool call within the attempt.

**A diagnostics page.** One page that shows whether Ollama, the models, the optional libraries, OCR and the keys are ready, with the fix for each; plus project statistics (attempts, failure causes, time per Task).

**A regression set on real models.** A fixed set of requests run against real local models, so changes to prompts and the planner are measured rather than judged by eye.

**Automation.** Scheduled tasks (run a project or a prompt at a time or on a repeat), notifications when a run needs you, and one inbox for everything waiting on approval. Mail and calendar connectors after that, with every action that sends or changes something held for approval.

**More than one Ollama.** Send Specialists to a second machine or a second Ollama, so a project can run larger models or in parallel.

## Later

- Request protection for the local API (a token and a Host-header check), before anything that lets the app be reached from another device.
- Operating desktop applications, after automation is solid.
- Windows and Linux, only once they are tested.

Priorities change with what testing on real hardware and models shows.
