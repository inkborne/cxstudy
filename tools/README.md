# Tools index

`tools/` contains maintenance, packaging and historical diagnostic scripts. Most
scripts expect an existing local session database and are intended for
maintainers, not normal application users.

## Build and release

- `fetch_browser_runtime.ps1` - download the pinned Chrome for Testing runtime
- `package_release.ps1` - create a clean Release ZIP without user data
- `bump_version.py` - increment application and Windows file versions
- `make_icon.py` - generate application icons
- `smoke_gui.py` - offscreen GUI smoke test and screenshots

## Progress and course inspection

- `bench_sync.py`
- `check_all_progress.py`
- `check_task_order.py`
- `dump_progress.py`
- `inspect_chapters.py`
- `inspect_course.py`
- `list_courses.py`
- `list_pending.py`
- `sync_all_progress.py`
- `sync_one.py`

## Browser, media and quiz diagnostics

Files prefixed with `diag_`, `probe_`, `test_`, `grab_` or `verify_` are
historical diagnostics used while investigating page and endpoint changes.
They may contain assumptions tied to a specific UI revision. Run them only
against your own account and review the relevant script before execution.

## Safety

Do not commit:

- account databases or browser profiles;
- cookies, tokens, passwords or API keys;
- captured requests containing personal data;
- generated logs or screenshots containing personal information.
