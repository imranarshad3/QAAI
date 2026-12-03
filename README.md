# Verity QA

A local-first QA platform: import requirements, derive test cases, run them in a
real browser against a target you have authorized, keep the evidence, raise
findings, and verify a developer's fix by rerunning the tests that failed.

- `backend/` — FastAPI + SQLModel + Alembic + Playwright, SQLite locally
- `frontend/` — React 19 + TypeScript + Vite, no UI framework
- `verity-qa-complete-documentation/docs/` — the specification this was built from

## Run it locally

Two terminals. The API first.

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"            # drop [dev] if you will not run the tests
alembic upgrade head                      # creates ./data/verity.sqlite3
python -m playwright install chromium     # only needed for browser runs
uvicorn app.main:app --reload --port 8000
```

Then the UI:

```bash
cd frontend
npm install
npm run dev                               # http://localhost:5173
```

Vite proxies `/api` to `127.0.0.1:8000`, so the browser stays same-origin and no
CORS setup is needed in development. `npm run build` emits `dist/`, which any
static server can host next to the API.

### Checks

```bash
cd backend  && ruff check . && pytest      # 47 tests
cd frontend && npm run build               # tsc -b && vite build
```

### Database

Migrations are the only way the schema changes: `alembic revision --autogenerate
-m "<change>"` then `alembic upgrade head`. `alembic downgrade -1` steps back.
SQLite is batch-altered, so column changes work locally. Set `VERITY_DB_URL` to a
`postgresql+psycopg://…` URL and run `alembic upgrade head` to move to PostgreSQL;
nothing in the code assumes SQLite.

## AI providers

Gemini, NVIDIA, Groq and OpenRouter are supported through one adapter interface.
Export the key for whichever you use **in the server's environment** before
starting the API:

| Variable | Provider |
| --- | --- |
| `GEMINI_API_KEY` | Google Gemini |
| `NVIDIA_API_KEY` | NVIDIA NIM |
| `GROQ_API_KEY` | Groq |
| `OPENROUTER_API_KEY` | OpenRouter |

Keys stay server-side: they are never stored in the database, never returned by
the API, and are redacted from logs and run events. The Providers screen shows
only whether a key is present plus its last four characters, and tests
reachability without echoing the key. Model lists come from each provider's own
API — no model name, availability or price is hardcoded. Per-task routing and
fallback order are chosen on that screen.

**Without any key the product still works**: projects, environments, manual
requirements and test cases, manual and automated browser runs, evidence,
findings, visual comparison, fix verification and reporting are all unaffected.
Only the eleven agents (extraction, planning, generation, exploration analysis,
triage, narrative, fix-prompt polish) need one.

Every setting, by name only, is in
[docs/CONFIGURATION.md](verity-qa-complete-documentation/docs/CONFIGURATION.md).
No `.env` file is read, written or created by this application.

## What is implemented

Phases 1–7 of the roadmap, as working screens over real endpoints:

- **Projects and environments** — CRUD, per-environment host allowlist, explicit
  authorization record, connection check that reports private-IP resolution and
  out-of-scope redirects.
- **Requirements** — document upload, AI extraction with a human review gate,
  acceptance criteria, ambiguity and conflict flags, approval.
- **Test design** — AI generation from approved requirements only, manual
  authoring, suites, regression flag.
- **Execution** — a serial in-process Playwright worker, live progress over SSE,
  step timeline, screenshots, console errors, failed requests, stop control,
  and manual result entry that records what a tester did by hand.
- **Browser safety** — runs refuse an unauthorized environment, enforce the host
  allowlist on every navigation and redirect, apply page/depth/timeout limits,
  require per-run approval for state-changing actions, and block payments, real
  email and SMS, purchases, publishing and destructive actions outright.
- **Exploration** — AI-driven crawl within scope producing a page and
  interaction inventory plus suggested tests that become cases only when a human
  approves each one.
- **Visual regression** — baselines keyed by route, browser, viewport, scale,
  colour scheme and locale; side-by-side, overlay and diff views; baseline
  history; approval required before a baseline becomes current.
- **Findings** — manual and result-linked, agent triage suggestions that never
  overwrite a human severity, evidence gallery, fix prompts for Claude Code and
  ChatGPT with credentials and URLs excluded by construction.
- **Fix verification** — reruns the failing test, the tests linked to the same
  requirement and an optional regression suite, compares against the original
  run, returns verified / not verified / blocked / inconclusive, attaches new
  evidence and reopens the finding on failure. Application source code is never
  modified.
- **Reporting** — traceability matrix, readiness gaps, coverage and trend charts
  drawn only from stored counts, report builder with HTML, Markdown, CSV and
  JSON export.

## Partial or deferred

- **Not covered by automated tests**: the browser runner, exploration, fix
  verification, visual comparison and the SSE stream have no integration tests.
  The 47 backend tests cover the API surface, validation, safety gates and the
  services around them.
- **PDF export** is not implemented; HTML prints cleanly. The `pdf` extra in
  `pyproject.toml` is declared but no renderer is wired to it. Two CSV exports
  exist (coverage, findings).
- **The worker is in-process and serial.** One run at a time, and a restart
  loses whatever was queued. Redis/Celery is Phase 8.
- **Phase 8 as a whole is deliberately out of scope**: authentication and RBAC
  (every actor is the local user), PostgreSQL in anger, a durable queue, object
  storage, monitoring, backups and CI.

## Security limits you should know

There is **no authentication**: anyone who can reach the API has full access, so
bind it to localhost. Uploaded documents are stored under the data directory and
served back only through the API with a project check. Evidence can contain
whatever the target page displayed — treat the data directory as sensitive.
Redaction covers known secret patterns in logs, events and fix prompts; it is a
safety net, not a guarantee.

## Hosting the UI

The frontend is a static bundle and can be hosted anywhere; the API cannot.
It needs a long-lived process for the Playwright browser, the SQLite file and
the in-process job worker, so a serverless host will not run it.

Point the hosted UI at a running API with one build-time variable:

| Variable | Meaning |
| --- | --- |
| `VITE_API_BASE` | Absolute origin of the Verity QA API, e.g. `https://qa-api.example.com`. Unset means same-origin, which is what the Vite dev proxy provides locally. |

Until it is set to a reachable API, the hosted UI loads and then shows a
connection error on every screen. That is deliberate: it never shows an empty
workspace as if the data were real.

The API has no authentication. Before exposing it beyond your machine, put it
behind one — otherwise anyone with the URL can start browser runs and read all
stored evidence.

Deploying the UI to Vercel:

```bash
cd frontend
vercel deploy --prod          # vercel.json sets the build and SPA rewrites
```
# QAAI
# QAAI
# QAAI
