# ccais-email-platform-api

Backend for the **self-service email automation platform** (Demo MVP).

FastAPI service that serves the platform API and runs a **config-driven flow
engine** in **dry-run only** mode. Classify + summarize nodes call Open WebUI
for real; file + reply nodes are **simulated** (no mail is ever modified). Core
Graph / OWUI / LLM logic is ported from `ccais-email-service`.

> Production path: Postgres via Alembic migrations. Still demo-scoped for auth
> (mock login), Graph (ROPC), and inline dry-run — see PRODUCTION.md for the rest.
## Layout

```
core/          ported, read-only-first logic
  graph/       ROPC auth + Graph client + read-only mailbox helpers
  owui/        Open WebUI chat client
  llm/         prompt batching + JSON parse
  templates/   seed flow templates (ACE taxonomy as data)
app/
  main.py      FastAPI entry (CORS, routers, startup seed)
  settings.py  .env-backed settings
  db.py        SQLite engine/session
  models.py    Tenant, Mailbox, Flow, Template, Run
  auth.py      mock login + role-based access
  services.py  wires core clients to settings
  routes/      session, mailboxes, flows, templates, runs
  engine/      interpreter + nodes (trigger/classify/summarize/file_sim/reply_sim)
```

## Run locally

Requires Python 3.11+.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env    # set DATABASE_URL + AZURE_*/GRAPH_*/OWUI_*/LITELLM_*

# Apply schema (required — the app no longer runs create_all on startup)
alembic upgrade head

uvicorn app.main:app --reload --port 8000
```

`DATABASE_URL` should be Postgres, e.g.
`postgresql+psycopg://user:pass@localhost:5432/ccais`. After model changes:
`alembic revision --autogenerate -m "…"` then `alembic upgrade head`.

Open http://localhost:8000/docs for the interactive API, or
http://localhost:8000/api/health to confirm config is loaded.

The app runs without Graph/OWUI creds (login, templates, flow CRUD all work),
but **preload** and **dry-run** need valid `AZURE_*/GRAPH_*` and LLM settings.
Users link mailboxes in the web app under **Inboxes**.

`GRAPH_USERNAME` is the ROPC service account that acquires the Graph token.
It needs Exchange access (e.g. Full Access / Mail.Read.Shared) to mailboxes
users link, plus **Mail.Send** so verification codes can be emailed from that
account. The Entra app needs the matching delegated permissions, admin-consented.

## Key endpoints

- `POST /api/session/login` `{email, role}` -> `{token}` (role: `user` | `admin`)
- `GET  /api/session/whoami`
- `GET  /api/mailboxes` (admin: all; user: own)
- `GET  /api/mailboxes/me/preload` -> inbox counts + folder tree (read-only Graph)
- `GET/POST/PUT/DELETE /api/flows[/{id}]`
- `GET  /api/templates`
- `POST /api/runs/dry-run` `{flow_id | document}` -> dry-run result
- `GET  /api/runs?flow_id=`

All routes except `/api/health` and `/api/session/login` require
`Authorization: Bearer <token>`.

## From demo to production (per the spike plan)

- SQLite -> PostgreSQL (JSONB flow docs, versioned).
- Inline dry-run -> Redis queue + engine-worker pool + leader-locked scheduler.
- Mock login -> Okta OIDC (PIV card), email-claim identity; ROPC -> app-only Graph + Application Access Policy.
- Simulated file/reply -> real Graph actions, gated by per-tenant write permission.

See [PRODUCTION.md](PRODUCTION.md) for the full recommended stack, rationale,
and migration sequencing.
