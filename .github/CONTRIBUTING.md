# Contributing

## Before contributing

- Read `DISCLAIMER.md`.
- Use only accounts, devices and data you are authorized to use.
- Never include credentials, cookies, browser profiles, captured private course
  data or generated databases in a commit.

## Development setup

```powershell
py -m pip install -r requirements-dev.txt
py -m pytest
py -m compileall -q main.py app tests tools
```

For GUI verification:

```powershell
py tools/smoke_gui.py _shots
```

## Pull requests

- Keep changes focused.
- Describe the user-visible behavior and the reason for the change.
- Add or update tests for defects and new behavior.
- Run the full test suite before submitting.
- Do not commit `data/`, `dist/`, `release/`, `vendor/`, browser profiles or
  diagnostic captures.

By submitting a contribution, you agree that it may be distributed under the
PolyForm Noncommercial License 1.0.0 used by this repository (noncommercial use only; see LICENSE).
