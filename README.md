# Signal Desk

[![tests](https://github.com/VIKASH1426/signal-desk/actions/workflows/tests.yml/badge.svg)](https://github.com/VIKASH1426/signal-desk/actions/workflows/tests.yml)

An offline shift-handover incident tracker: a lead creates and assigns incidents, engineers
resolve their own, and every change is kept in a timeline that survives restarts.

![The on-call desk with sample incidents](docs/images/desk.png)

Built with FastAPI, SQLite and plain HTML, CSS and JavaScript: no build step and no external services.

## Design notes

- **Roles are enforced on the server.** Leads create, assign and reopen; engineers resolve only their own.
- **Simultaneous edits are safe.** Each incident has a version number, and an out-of-date change gets a 409 instead of overwriting newer work.
- **The history is part of the data.** Every create, assign, resolve and reopen is stored with who did it and when.

## Start

Needs Python 3.11 or newer. Run these from the project folder. `ARENA_DB` is the absolute path of
the SQLite file; it is created, with the demo users, on first start. Its folder must already exist.

PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
$env:ARENA_DB = "$PWD\signal-desk.db"
.venv\Scripts\python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

bash (Git Bash on Windows; on macOS or Linux use `.venv/bin/python`):

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
export ARENA_DB="$PWD/signal-desk.db"
.venv/Scripts/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Then open http://127.0.0.1:8000/. `GET /health` returns `{"ok": true}` when the server is ready.

## Test

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m playwright install chromium
.venv\Scripts\python -m unittest discover -s tests -v
.venv\Scripts\python -m ruff check app.py tests
```

The tests start their own servers on temporary databases, so `ARENA_DB` does not need to be set.
The browser tests write screenshots to `docs/screenshots/` (git-ignored).

## Roles and demo sign-in

All three demo users have the password `Arena-demo-42!`. These are local fixtures only.

| User | Role | Can |
|---|---|---|
| `lead` | lead | create incidents, reassign open ones, resolve and reopen any |
| `alex` | engineer | see all incidents and history, resolve their own open ones |
| `sam` | engineer | the same as `alex` |

Another person's change shows up after your next action or a page reload. If you act on an
out-of-date incident, you see the latest version and can try again.

## Limitations

- Sessions do not expire; they last until you sign out.
- There is no sign-in rate limit.
- The folder for `ARENA_DB` must exist; the server does not create it.
- If another program locks the database for more than 10 seconds, the request fails with a plain 500.
- No registration, password change or deleting of incidents. Demo use on one machine only.

Built with AI coding agents. I set the requirements, made the design decisions and approved the results.

## Licence

[MIT](LICENSE).
