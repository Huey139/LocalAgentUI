# Backend Automated Tests

This directory contains executable automated tests (unit, integration, and regression tests). These are test source files, not test execution logs.

Run the backend test suite from the repository root:

```bash
python -m pytest -q backend/tests
```

Test execution reports should be stored separately from test source files if persistent QA evidence is required.
