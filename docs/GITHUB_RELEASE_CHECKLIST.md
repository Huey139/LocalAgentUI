# Release Procedure

Follow these steps for every version published to GitHub.

## Version numbers

The project uses four-part versions `A.B.C.D` (for example `2.22.7.2`).

- **B**: a major change in how the system works (for example, Task contracts and the step planner in 2.22).
- **C**: a new feature or requirement.
- **D**: a bug fix on top of that feature.

The version appears in three places, and they must match:

1. `VERSION`. The backend reads it; it is shown in the sidebar and returned by `/api/status`.
2. `frontend/package.json` and `frontend/package-lock.json`, in the `"version"` field.
3. The status line near the top of `README.md` / `README_CN.md`.

## Steps

1. **Update the version** in the three places above.
2. **Write the changelog** at the top of `CHANGELOG.md`, following the merged layout:
   - a new feature (C changes) gets a `### 2.B.C — <title>` entry under its `## 2.B` section, with `Why` / `Added` / `Changed` / `Fixed` subsections (`####`);
   - a bug fix (D changes) adds one line under `#### Follow-up patches` of its feature entry: `- **2.B.C.D** — <what was wrong>`;
   - a major change (B changes) starts a new `## 2.B — <theme>` section.
   Longer test notes and reasoning can go in `docs/releases/archive/` or the release description; keep the CHANGELOG readable.
3. **Verify**:
   ```bash
   .venv/bin/python -m pytest -q backend/tests
   cd frontend && npm run build && cd ..
   ```
4. **Check the working tree**:
   ```bash
   git status --short
   ```
   Make sure no `.patch`, `.rej`, `.orig`, `.tmp`, databases, logs, `.env` or workspace files are listed. `.gitignore` covers these, but check anyway.
5. **Commit and tag**:
   ```bash
   git add -A
   git commit -m "Release V2.22.7.2: <title>"
   git tag -a v2.22.7.2 -m "V2.22.7.2 — <title>"
   git push origin main --tags
   ```
6. **Publish a GitHub Release**: go to Releases → Draft a new release, choose the tag, use `V<version> — <title>` as the title, and paste the matching `CHANGELOG.md` entry as the description.

## Tips

- Commit each version when it is done. Don't let several versions pile up uncommitted; one commit per version keeps `git log`, tags and the changelog aligned.
- Delete leftover patch files once they have been applied. A `*.rej` file means a hunk did not apply; check it before deleting.
- The repository is experimental and primarily tested on macOS; keep that caveat in the README.
