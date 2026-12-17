# From Demo to Production: Recommended Tech Stack

This document maps each shortcut taken in the demo to a production-grade
choice, with rationale and a migration path. The demo was deliberately built so
that every seam below is isolated - swapping a piece means replacing one module,
not rewriting the app.

**Scale target:** thousands of users (design for ~5k users, ~1–2k onboarded
mailboxes, ~1–2k active schedules, ~50–150 peak concurrent runs). User count
itself is not the hard problem - concurrent runs, Graph throttling, schedule
alignment, and LLM spend are. Size capacity against mailboxes and peak runs,
not logins.

## At a glance

| Area | Demo today | Production recommendation |
|---|---|---|
| API framework | FastAPI + uvicorn `--reload` | Keep FastAPI; gunicorn w/ uvicorn workers, containerized |
| Database | SQLite file | PostgreSQL 16 + pgvector + connection pooler (PgBouncer / CNPG pooler) |
| Migrations | `create_all()` on startup | Alembic (CI-driven migration job) |
| Flow execution | Inline, synchronous, in the request | Redis-backed worker pool (ARQ or Celery) with per-tenant fairness; Temporal if flows grow |
| Scheduling | Simulated `schedule` node | DB-backed schedules + leader-locked scheduler with jitter + enqueue batch caps |
| Run progress | In-request SSE | Redis pub/sub + durable `run_events` for catch-up |
| User auth | Mock base64 token | Okta OIDC with PIV card sign-on, email-claim identity, group-based RBAC |
| Graph access | ROPC service account | App-only client credentials + Application Access Policy + 429-aware client |
| Mail triggers | Poll folder on dry-run | Graph change notifications (webhooks) + delta queries; subscription renewer |
| LLM gateway | Open WebUI + LiteLLM side by side | LiteLLM proxy as the single gateway; virtual keys + concurrency caps |
| RAG / vectors | Simulated `embed_rag` node | pgvector in the same Postgres (Qdrant if scale demands) |
| Secrets | `.env` file | Vault-backed K8s secrets (External Secrets Operator or CSI driver) |
| Observability | `logging` to stdout | structlog + OpenTelemetry → Prometheus/Grafana; Langfuse for LLM traces |
| Deployment | `uvicorn` on a laptop | Kubernetes (Helm/Kustomize), existing CI/CD pipeline |

---

## Infrastructure (Kubernetes)

The platform targets a Kubernetes cluster. Everything below deploys from the
**same application image** with different entrypoints, plus two stateful
services. CI/CD already exists; these are the workloads it deploys.

### Workloads

| Workload | Kind | Replicas | Entrypoint / notes |
|---|---|---|---|
| `api` | Deployment + Service + Ingress | 2+ | gunicorn w/ uvicorn workers; stateless, scale on CPU; never executes flows |
| `worker` | Deployment | 1..N | ARQ/Celery worker; scale on queue depth (KEDA `redis` scaler); fair dequeue |
| `scheduler` | Deployment | 1 (leader-locked) | scan due schedules with jitter/batch caps, enqueue runs |
| `litellm` | Deployment + Service | 2+ | LiteLLM proxy; cluster-internal only; size for concurrent node LLM calls |
| `web` | Deployment or static hosting | 2 | SPA behind the same Ingress host as the API (kills the permissive CORS config) |
| `migrate` | Job (pre-deploy hook) | - | `alembic upgrade head`, run by the pipeline before rollout |

### Stateful services

- **PostgreSQL 16 with pgvector** - a managed offering if the environment
  provides one; otherwise **CloudNativePG** operator in-cluster (HA, backups,
  PITR are its job, not a hand-rolled StatefulSet's). One database serves app
  tables, schedules, run history, and vectors. Put **PgBouncer** (or the CNPG
  pooler) in front - API replicas plus N workers will exhaust direct connections
  without it.
- **Redis (HA)** - managed Redis or Sentinel/cluster via the Bitnami chart. At
  thousand-user scale the queue is not an optional SPOF: use a highly available
  offering, not a single pod. It carries three things: the **job queue**,
  **run-progress pub/sub**, and the **scheduler leader lock**. Queue durability
  should survive a failover; jobs are also re-derivable from the `schedules`
  table if needed.

**No dedicated message broker.** Redis *is* the queue - RabbitMQ/Kafka would
add operational weight for throughput this platform will not see at the design
target. Postgres-as-queue (`FOR UPDATE SKIP LOCKED`) is acceptable only for a
tiny pilot; do not use it once live run progress and multiple worker replicas
matter.

**Why not Kubernetes CronJobs for schedules?** Schedules are *per-flow user
data* created and edited at runtime in the builder - modeling them as cluster
objects would mean the API writing CronJob manifests on every save. A
`schedules` table plus one scheduler loop keeps schedule state where the rest
of the flow state lives, with normal transactions and auditability.

### Load model (design assumptions)

| Dimension | Conservative | Design target | Stress |
|---|---|---|---|
| Active users | 1–2k | ~5k | 10k+ |
| Onboarded mailboxes | 200–500 | 1–2k | 5k+ |
| Active scheduled flows | 100–300 | 1–2k | 5k+ |
| Peak concurrent runs | 10–30 | 50–150 | 300+ |
| LLM calls / busy hour | 1–5k | 20–50k | 100k+ |

Design and alarm against the middle column. If production trends toward Stress,
accelerate Redis HA verification, Graph client hardening, and tenant fairness
before new feature work. The ceilings that hit first are almost always **Graph
429s** and **LLM latency/cost**, not FastAPI or Postgres CPU.

### Execution model: what runs a flow, and when

The key shift from the demo: today the API executes flows inline in the HTTP
request. In production **the API never executes anything** - it persists and
enqueues; workers are the only processes that run the engine.

Lifecycle of a flow saved with a `schedule` node set to every 15 minutes:

1. **Save/activate** - the API writes the flow document to Postgres (as
   today), scans it for a `schedule` node, and upserts a `schedules` row:
   `flow_id`, cron expression (`*/15 * * * *`), timezone, `next_run_at`,
   `enabled`, pinned flow version. Seed `next_run_at` with **per-schedule
   jitter** so aligned crons do not all fire in the same second. Nothing
   executes on save. Deactivating the flow flips `enabled` off.
2. **Scheduler fires** - every ~30s the scheduler (holding the leader lock)
   runs `SELECT … FROM schedules WHERE next_run_at <= now() AND enabled FOR
   UPDATE SKIP LOCKED` with a **max batch per tick**, enqueues
   `{run_id, flow_id, flow_version, tenant_id}` to Redis for each due row, and
   advances `next_run_at` (again with jitter). It converts "time passed" into
   "job enqueued" - it never runs flows itself.
3. **Worker executes** - a worker pops the job under a **fairness policy**
   (per-tenant or per-mailbox caps so one busy mailbox cannot starve the
   pool), loads the pinned flow document, creates a `Run` row (`running`), and
   executes the existing interpreter (`run_flow_events` moves into the worker
   unchanged - it is already a pure function of `(document, deps)`). Node-by-
   node progress is written to a durable `run_events` table *and* published to
   Redis pub/sub channel `run:{run_id}`; the result and final status land on
   the `Run` row. Retries/timeouts live in this layer.
4. **UI observes (optionally)** - the API's SSE endpoint hydrates from
   `run_events` then subscribes to `run:{run_id}`, so late joiners and API
   replica failover still see progress. If nobody is watching, results simply
   land in run history.
5. **Manual "run now"** - same path minus the scheduler: the API enqueues
   directly and returns the `run_id`.

### Cluster plumbing

- **Ingress** (nginx/other) terminating TLS for `web` + `api` on one host.
- **NetworkPolicies**: only `api`/`worker`/`scheduler` reach Postgres and
  Redis; only `api`/`worker` reach `litellm`; `litellm` is the only egress to
  model providers.
- **Secrets** via External Secrets Operator or the Secrets Store CSI driver
  backed by the org's vault - no secrets in manifests or images.
- **PodDisruptionBudgets** for `api` and `worker`; the `scheduler` is safe to
  restart at any time (the lock and `next_run_at` make fires idempotent-ish;
  the queue dedupes on `run_id`).

---

## 1. Database: SQLite → PostgreSQL

**Choice:** PostgreSQL 16 with pgvector (managed offering if available,
otherwise CloudNativePG in-cluster - see Infrastructure above), accessed
through the existing SQLModel/SQLAlchemy layer behind a connection pooler.

- Flow documents (`Flow.document`) move from a generic `JSON` column to
  **JSONB**, which gets indexing (`GIN`) and in-place querying - useful for
  "find all flows containing a `chat_bot` node" style admin queries.
- Add a `flow_versions` table (flow_id, version, document, author, timestamp)
  so activating a flow pins a version and runs are reproducible/auditable.
- Replace startup `create_all()` with **Alembic** migrations; the demo's
  `db.py` already keys connect args off the URL, so the swap is the
  `DATABASE_URL` plus a migration baseline.
- `Run.result` also becomes JSONB with a retention policy (e.g. prune raw
  results after 90 days, keep the summary row). Index run list queries by
  `mailbox_id` / `tenant_id` + `created_at` so history stays fast as volume
  grows.
- Add `run_events` (run_id, seq, payload, created_at) for durable progress;
  retain briefly (days) or until the run completes, whichever policy fits
  storage budgets.

## 2. Execution: inline dry-run → queue + workers

**Choice:** Redis + a Python worker pool. **ARQ** is
the lightest fit for an asyncio/FastAPI codebase; **Celery** if the team wants
the batteries (retries, rate limits, flower). Either way:

- `POST /api/runs` enqueues a job and returns a run id; progress is dual-path:
  Redis pub/sub for live subscribers and `run_events` for catch-up / any API
  replica.
- The interpreter (`app/engine/interpreter.py`) moves into the worker image
  unchanged - it's already a pure function of `(document, deps)`.
- Per-node timeouts and retries live in the worker, not the engine, so node
  runners stay simple.
- **Multi-tenant fairness:** bound concurrent jobs per tenant/mailbox (queue
  keys, semaphores, or weighted fair dequeue). Without this, one mailbox's
  schedule or manual fan-out can monopolize workers and Graph quota.
- **Backpressure:** when queue depth or Graph/LLM error rates cross thresholds,
  shed or delay new enqueues rather than accepting unbounded lag.

**When to reach for Temporal:** if flows gain real write actions, human
approval steps, or long waits (e.g. "wait 2 days, then follow up"), a durable
workflow engine (Temporal, which runs well on K8s via its Helm chart) beats
hand-rolled queue state machines. Don't start there; start with Redis +
workers. Revisit if schedule-scan lag or long-running waits outgrow this model.

## 3. Scheduling: simulated node → real scheduler

The `schedule` node currently just records intent. In production:

- Persist schedules to a `schedules` table when a flow with a schedule node is
  **activated** (frequency, cron expression, timezone, flow version).
- A single leader-locked scheduler process (Postgres advisory lock or Redis
  lock) scans due schedules and enqueues runs - this avoids duplicate fires
  when running multiple replicas.
- **Thundering-herd controls:** apply per-schedule jitter when setting
  `next_run_at`, and cap how many due rows are enqueued per scheduler tick.
  Aligned `*/15` / hourly crons otherwise stampede Graph and LiteLLM at the
  top of the interval.
- Alarm on **scheduler lag** (`max(now() - next_run_at)` for due rows). Shard
  the scheduler (hash of `schedule_id`) only if lag grows under load - not as
  a day-one requirement.
- With Celery, this is Celery Beat + `django-celery-beat`-style DB schedules;
  with Temporal, native cron schedules replace the whole component.

## 4. Identity: mock login → Okta OIDC (PIV smart card)

The demo's `auth.py` hands out unsigned base64 tokens. Production: users
authenticate with their **PIV card through Okta**, and the platform keys
everything off the **email claim** in the resulting token.

- **Okta (OIDC)** as the identity provider, with PIV/CAC smart-card auth
  configured as the Okta sign-on method. The SPA uses the **Okta Auth JS /
  React SDK** (auth code + PKCE) and sends Okta-issued access tokens.
- The API validates JWTs against the Okta org's JWKS (`PyJWT` + cached keys,
  or `okta-jwt-verifier`), checking audience, issuer, and expiry.
- The verified **`email` claim becomes the principal identity** - it's already
  the key used for mailbox linking (`user_mailboxes` / linked mailbox emails),
  so authorization logic carries over unchanged: a user sees only
  mailboxes onboarded to their email.
- Roles come from **Okta groups** mapped into a `groups` claim (e.g.
  `platform-admins` → admin), replacing the self-declared `role` field.
  `Principal` and `require_admin` keep their shape; only `_decode_token`
  changes.
- Note the identity split this creates: **Okta authenticates the user**, while
  **Graph access is app-only against Entra** (section 5). The user's Okta
  email is matched to onboarded mailboxes in our DB - the user never holds a
  Graph token, so mailbox email casing/aliasing should be normalized at
  onboarding time.
- Add per-route rate limiting at the Ingress/gateway layer rather than
  in-process.

## 5. Microsoft Graph: ROPC → app-only + access policy

ROPC is deprecated by Microsoft and breaks with MFA/passwordless - it cannot
ship. Replace with:

- **Client credentials flow** (app-only) using a certificate stored in the
  org's vault, via MSAL's confidential client.
- **Application Access Policy** in Exchange Online scoping the app to an
  allow-listed mail-enabled security group - this is what makes "the platform
  can only touch onboarded mailboxes" a hard guarantee instead of a code path.
- Real (non-simulated) `file`/`reply` nodes then use `Mail.ReadWrite` /
  `Mail.Send` application permissions, gated by a per-mailbox `write_enabled`
  flag set during onboarding.
- Replace poll-on-run triggers with **Graph change notifications** (webhook
  subscriptions with lifecycle renewal) plus **delta queries** for catch-up,
  so active flows react to mail in near-real-time instead of on demand.

**Graph is the hard scale ceiling.** Worker replicas will not help if the app
is throttled. Build the Graph client for production load from day one:

- Per-mailbox concurrency semaphores (and a global app budget) so fan-out does
  not amplify 429s.
- Respect `Retry-After` with exponential backoff; surface Graph 429 rate as a
  first-class metric and alarm.
- Prefer delta queries over full folder lists; avoid N+1 message fetches inside
  nodes.
- A dedicated **subscription renewer** (can live in `scheduler` or a small
  loop on `worker`) with jittered renewals - Graph subscription quotas and
  lifecycle notifications become an ops concern at thousands of mailboxes.
- Do not enable live webhooks until subscription create/renew/delete is
  proven in a non-prod tenant.

## 6. LLM layer: consolidate on LiteLLM

The demo grew two LLM paths (Open WebUI for classify/summarize, LiteLLM for
the chat bot). Production should have **one**:

- Run the **LiteLLM proxy** as the single OpenAI-compatible gateway. Point
  `classify`/`summarize` at it too and delete the OWUI client. Run **2+**
  replicas sized for concurrent node calls (classify + summarize + chat in
  parallel branches).
- Use LiteLLM's **virtual keys** for per-tenant/per-flow budgets, rate limits,
  and spend tracking; model routing and provider fallbacks come free.
- Cap worker→LiteLLM concurrency and circuit-break on timeout/error spikes so
  a model outage does not pile the run queue infinitely.
- Prefer **structured outputs / JSON mode** for classify instead of the
  regex-parse in `core/llm/parse.py` - cheaper failure handling.
- Add **Langfuse** (or LiteLLM's built-in logging callbacks) for prompt/trace
  observability: per-node latency, token spend per tenant, drift review.
  Alarm on LLM timeout rate and **$/tenant** (or $/run) from day one.

## 7. RAG: simulated embed → pgvector

- Start with **pgvector** in the same Postgres - one database to operate, and
  mailbox-scale corpora (10³–10⁵ chunks per tenant) are well within its range.
  Use an appropriate index (e.g. HNSW) and keep embeddings tenant/mailbox-
  scoped. Move to a dedicated store (Qdrant, Azure AI Search) only if p95
  search latency or corpus size forces it.
- Embedding jobs run in the same worker pool; the `embed_rag` node enqueues
  and reports progress rather than embedding inline.
- Chunking: token-based (~512 tokens with overlap) via `tiktoken`, keyed by
  message id + folder so re-runs upsert instead of duplicating.
- The chat bot node's `contextSource` gains a `rag` option: embed the prompt,
  similarity-search the collection, and stuff top-k chunks - the seam already
  exists in `RunContext.rag_index`.

## 8. Configuration and secrets

- Replace raw `os.environ` + `.env` with **pydantic-settings** (typed,
  validated at boot, fails fast on missing config).
- Secrets (Graph cert, LiteLLM master key, DB password) live in the org's
  vault and reach pods via **External Secrets Operator** or the **Secrets
  Store CSI driver** - no credentials in manifests or images. Local dev keeps
  `.env` via pydantic-settings' dotenv support.

## 9. Observability

- **structlog** for JSON logs with request/run/node correlation ids, scraped
  by the cluster's log pipeline (Loki/Fluent Bit or whatever is in place).
- **OpenTelemetry** auto-instrumentation for FastAPI, SQLAlchemy, and HTTP
  clients, exported through an **OTel Collector** to the cluster's
  Prometheus/Grafana/Tempo stack.
- **Sentry** for exception tracking on API and workers.
- Metrics worth alarming on from day one:
  - run failure rate, node error rate by type
  - Graph 429s and Graph latency
  - LLM latency / timeout rate and spend per tenant
  - queue depth and age of oldest job
  - scheduler lag (`next_run_at` overdue)
  - Postgres pool wait time / connection saturation
  - Redis memory and failover events

## 10. Deployment and CI/CD

CI/CD already exists; the deploy targets are the Kubernetes workloads in the
Infrastructure section (one image, three entrypoints: `api`, `worker`,
`scheduler`, plus the `migrate` Job as a pre-deploy hook).

- Package with **Helm** (or Kustomize overlays) so per-env config is values,
  not manifest copies.
- Pipeline order per release: build/push image → run `migrate` Job → roll
  `api`/`worker`/`scheduler`. Alembic migrations must stay
  backward-compatible one version so old pods can serve during rollout.
- Testing seams that already exist: the engine is pure, and Graph/LLM clients
  are constructor-injected, so unit tests mock at `NodeDeps` and integration
  tests use `respx`-style HTTP mocks. Add `ruff` + `mypy` + `pytest` gates on
  PR if not already present.
- Keep the Entra app registration and Exchange Application Access Policy in
  reviewable IaC/scripts - those two especially should not be portal clicks.
- Load-test the Graph and LiteLLM paths (not just the API CRUD surface) before
  enabling broad schedule activation or webhooks.

---

## Suggested sequencing

1. **Foundations** - Postgres + Alembic + connection pooler, pydantic-settings,
   vault-backed secrets, structlog/OTel, Helm charts for the K8s workloads,
   run-result retention policy. No feature change; kills the riskiest demo
   debt and installs capacity basics early.
2. **Identity & Graph** - Okta OIDC (PIV) on both apps with email-claim
   identity; app-only Graph + access policy; Graph client with 429 budget,
   per-mailbox semaphores, and a subscription lifecycle job (even before
   webhooks are user-facing). ROPC removal is the single most important
   security item; Graph hardening is the single most important scale item.
3. **Async engine** - Redis HA + workers + KEDA, durable `run_events` with
   pub/sub SSE, DB-backed scheduler with jitter and enqueue batch caps,
   per-tenant fairness and backpressure. The `schedule` node becomes real
   here.
4. **LLM consolidation** - LiteLLM proxy for everything (2+ replicas),
   virtual keys, concurrency caps, Langfuse. `chat_bot` is already there;
   migrate classify/summarize.
5. **Real actions & RAG** - pgvector embedding pipeline (HNSW, tenant-scoped),
   real file/reply behind per-mailbox write gates, Graph webhooks for live
   triggers only after subscription ops is proven in non-prod.
6. **Scale triggers (only if needed)** - Temporal if human-approval or
   multi-day waits appear; Qdrant if pgvector p95 forces it; sharded
   scheduler if due-scan lag grows under the design target.
