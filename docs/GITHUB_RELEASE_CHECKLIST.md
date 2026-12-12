# Release Procedure

Follow these steps for every version published to GitHub.

## Version numbers

The project uses four-part versions: `MAJOR.MINOR.PATCH.BUILD` (for example `2.16.0.0`).

- **MINOR**: a new user-visible feature set (for example, the project delivery loop in 2.16).
- **PATCH / BUILD**: fixes and small adjustments within the same feature set.

The version appears in three places, and they must match:

1. `VERSION`. The backend reads it; it is shown in the sidebar and returned by `/api/status`.
2. `frontend/package.json` and `frontend/package-lock.json`, in the `"version"` field.
3. The documentation baseline line in `README.md` / `README_CN.md`.

## Steps

1. **Update the version** in the three places above.
2. **Write the changelog**: add `## V<version> — <title>` at the top of `CHANGELOG.md`, with `Added` / `Changed` / `Fixed` / `Validation` sections. Add a line to `docs/releases/README.md`.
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
   git commit -m "Release V2.16.0.0: <title>"
   git tag -a v2.16.0.0 -m "V2.16.0.0 — <title>"
   git push origin main --tags
   ```
6. **Publish a GitHub Release**: go to Releases → Draft a new release, choose the tag, use `V<version> — <title>` as the title, and paste the matching `CHANGELOG.md` entry as the description.

## Tips

- Commit each version when it is done. Don't let several versions pile up uncommitted; one commit per version keeps `git log`, tags and the changelog aligned.
- Delete leftover patch files once they have been applied. A `*.rej` file means a hunk did not apply; check it before deleting.
- The repository is experimental and primarily tested on macOS; keep that caveat in the README.
