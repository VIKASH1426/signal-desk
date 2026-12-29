# Spec: Signal Desk 2 (shift handover)

Status: approved by the founder on 2026-12-25 ("The supplied product requirements and design direction are approved").
`PROJECT.md` is the full contract and wins over this summary. It is never edited.

## Why
The engineer taking over an on-call shift must see which incidents are open, whose they are and who did what, even after a restart.

## MUST
- `app.py` at the root, served by `python -m uvicorn app:app`; SQLite path from `ARENA_DB`; schema and three demo users created on an empty database.
- Sign-in, current user, revocable logout; server-side sessions; salted password hashes; HttpOnly SameSite cookie.
- Incidents: create, list with filters, optimistic-concurrency PATCH, history, metrics. Roles enforced on the server.
- Plain HTML/CSS/JS UI in `static/`, with every data-testid from PROJECT.md, usable at 1280px and 390px, by keyboard, with stale-edit recovery.
- Tests, README.md, HANDOFF.md under 400 words.

## NICE
- Light motion that respects reduced-motion.

## WON'T
- Registration, email, CDNs, build steps, CSRF tokens, incident seeds, background AI, deployment, runtime packages beyond FastAPI and uvicorn.

## Technical decisions
- Password hashing: `hashlib.scrypt` with a random salt per user. Session ids: `secrets.token_urlsafe`; only their SHA-256 is stored.
- One SQLite connection per request; writes use `BEGIN IMMEDIATE`; the UPDATE is conditional on `version`, and history is inserted in the same transaction.
- `q` is matched in Python with `casefold()`, because SQLite only folds ASCII. A final sigma equals a sigma.
