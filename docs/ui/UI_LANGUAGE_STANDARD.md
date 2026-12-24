# Interface language standard

Settings → Language chooses Chinese or English (or follows the system). Everything the app itself writes follows that choice: pages, buttons, statuses, notices, error messages, the start and stop scripts, and the model's own words in answers and project text. Nothing the app writes mixes the two languages in one label or sentence.

## What stays as it is

- **Proper nouns and identifiers**: product and library names (Ollama, Excel, pandas), model names, file names, tool and capability IDs, code, paths and SQL.
- **Content the app read**: a document, page, OCR result or search result is shown in its own language. It is translated only when you ask for a translation or for output in another language, and then at the point the output is written, not when it is read.
- **Your own text**: project names, Task text you edited, chat messages.

## How it is built

| Where | Mechanism |
|---|---|
| Frontend text | `tx("中文", "English")` in `frontend/src/i18n.js`; every user-facing string in a component passes through it |
| Backend values shown in the UI (statuses, priorities, categories) | stay English in data and API; `enumText()`, `statusText()`, `categoryText()` translate them for display only, so filters and comparisons keep working |
| Backend messages (errors, notices, activity labels) | written in English, as with gettext; `localize()` in `backend/core/messages.py` returns the Chinese text at the boundary (the HTTP error handler, chat activity, project notices). A message missing from the catalogue is shown as written |
| Model output | `backend/core/language.py` gives the model one output-language rule: its own words in the interface language, quoted or source content unchanged. Plan, Task and report text follow `LOCAL_AGENT_PROJECT_TEXT_LANGUAGE` (default: the interface language) |
| Scripts | `t "中文" "English"` in the `.command` files, from the saved setting |

## Rules for new text

- Wrap every new user-facing string in the frontend with `tx`; never translate a value that is also used as a key, an ID or a filter value; translate its display instead.
- Write backend messages in English and add the Chinese line to the `ZH` catalogue in `messages.py`. Values go in `{}` placeholders so one entry matches every value.
- Do not show both languages side by side unless the content is meant to be bilingual.
- Lay out for the longer of the two texts; do not truncate one language to fit.
