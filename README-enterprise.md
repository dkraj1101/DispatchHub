# DispatchHub Enterprise Lab

A React dispatch desk and driver portal backed by Python services. Plan a route,
assign an active driver, record delivery attempts, and handle driver questions.
Operations, DocuMind, Worker, and Keycloak each have a separate logical
PostgreSQL database and runtime role on one PostgreSQL server. Kafka carries
events from the Operations transactional outbox, Redis rate-limits chat
submissions, and the independent Worker uses internal APIs rather than reading
Operations or DocuMind tables. A self-hosted Keycloak realm authenticates
users; Operations maps verified identities to dispatcher or driver roles.
Existing DocuMind records are imported once from the previous SQLite volume,
which remains untouched.
The frontend is written in TypeScript; TanStack Query manages API data loading,
caching, and updates, while React state is used for local form and view state.

## Start with Docker Compose

Run these commands from a terminal with Docker Engine and Compose available.
In Codespaces, forward port 8080 privately. On your computer, open
http://localhost:8080.

```bash
# New installations only; do not overwrite existing credentials.
cp -n .env.example .env
```

Set `KEYCLOAK_ADMIN_PASSWORD`, `POSTGRES_PASSWORD`, each service database
password, and `SERVICE_TOKEN` to strong local development secrets. Set
`DISPATCHER_EMAIL` to the email address that will own the dispatcher account.
Use distinct URL-safe database passwords (for example, random hex strings).
For an existing PostgreSQL volume, retain its current admin password. Keep all values in the ignored
`.env` file.
The optional `OPENAI_API_KEY` enables generated document answers; dispatch and
driver workflows work without it. Do not commit `.env` or use these local
development settings on a public deployment.

If you are upgrading an existing Compose install that used Keycloak's local
database, first export its realm and users while preserving its named volume:

```bash
docker compose stop web worker operations documind keycloak
docker compose --profile migration run --rm --no-deps keycloak-export
```

Set `KEYCLOAK_IMPORT_DIR=./keycloak/local-import` in `.env` before starting the
updated stack. The export directory is ignored by Git and contains credential
data. Do not publish or commit it. The old Keycloak volume and the original
`dispatch` database are retained.

```bash
docker compose up -d --build
```

Open http://localhost:8080. For the first dispatcher login, open Keycloak at
http://localhost:8081 using the bootstrap admin credentials. In the
`dispatchhub` realm, create a user matching `DISPATCHER_EMAIL`, mark the email
as verified, and set a password. On first sign-in DispatchHub creates that
dispatcher role in PostgreSQL.

Dispatchers create active driver records with unique email addresses. Create
each driver's matching user in Keycloak and verify the email before sign-in.
After authentication, drivers see only their own portal; dispatchers see
dispatch operations, document tools, and read-only driver inspection. Backend
authorization independently enforces the same roles and driver ownership.

## Database ownership and migration

The database-bootstrap job creates `dispatch_operations`,
`dispatch_documind`, `dispatch_worker`, and `dispatch_keycloak` with distinct
runtime roles. The database-migrate job copies existing Operations and
DocuMind records from the original `dispatch` database. A completion marker in each
target makes reruns safe. Conflicts abort rather than silently skipping data.
Bootstrap restricts connection privileges on the dedicated cluster; neither job
rewrites legacy rows. Back up the volumes before upgrading. Existing DocuMind
records in the mounted SQLite volume are then imported once into the
DocuMind database; the volume remains read-only. Additive schemas initialize
automatically, and fictional DocuMind sample records are seeded only when
needed.

Operations owns drivers, routes, assignments, outbox events, availability,
waves, SMS outbox, support messages, and app roles. DocuMind owns document
passages and Copilot records. Worker owns processed-event receipts. Keycloak
owns its identity-provider schema. Web has no database credentials. Worker
claims/publishes Operations outbox events, processes support through internal
Operations and DocuMind APIs, and claims SMS through Operations; it only writes
its own processed-event database.

To inspect the databases with DBeaver, connect to `localhost:5432` using the
matching database and role below. Use the corresponding password from `.env`:

| Database | Username / role | Owner |
| --- | --- | --- |
| `dispatch_operations` | `dispatch_operations_app` | Operations |
| `dispatch_documind` | `dispatch_documind_app` | DocuMind |
| `dispatch_worker` | `dispatch_worker_app` | Worker |
| `dispatch_keycloak` | `dispatch_keycloak_app` | Keycloak |

The administrative `dispatch` database remains available for migration and
legacy inspection. App containers do not use its admin credentials. Connect
with the following command to inspect it:

```bash
docker compose exec postgres psql -U dispatch -d dispatch
```

Try these read-only SQL statements:

```sql
SELECT id, name, driver_id, status, next_stop FROM delivery_routes;
```

Run equivalent read-only queries after connecting to `dispatch_operations` to
inspect the migrated/current records.

Each operational write and its outbox row commit together. The worker publishes
the event and then marks it published; a crash can replay an event. Chat
updates use the event ID and only change queued requests, so replay cannot
overwrite a dispatcher reply. Test this path with
`docker compose stop worker`, submit a question, then run
`docker compose start worker`. The saved request should leave the queue.
When Redis is unavailable chat continues without rate limiting in this lab.

## Local Kubernetes learning deployment

Use a local kind cluster with a default persistent-volume provisioner. Build
and load the same images that Compose uses:

```bash
docker build -t dispatchhub-backend:local backend
docker build -t dispatchhub-web:local .
kind create cluster --name dispatchhub
kind load docker-image --name dispatchhub dispatchhub-backend:local dispatchhub-web:local
kubectl create namespace dispatchhub
```

Create the realm ConfigMap and `deploy/k8s.local.env` with
`DATABASE_ADMIN_URL`, `LEGACY_DATABASE_URL`, `OPERATIONS_DATABASE_URL`,
`DOCUMIND_DATABASE_URL`, `WORKER_DATABASE_URL`, `POSTGRES_PASSWORD`, each
service database password, `KEYCLOAK_DB_PASSWORD`, `SERVICE_TOKEN`,
`DISPATCHER_EMAIL`, `KEYCLOAK_ADMIN_PASSWORD`, and optionally `OPENAI_API_KEY`.
The three service URLs are complete PostgreSQL connection strings for their
matching app roles and databases. Keep the two admin/legacy URLs scoped to the
bootstrap and migration Jobs only. Run the database Jobs before relying on the
application deployments. The local Keycloak endpoints are configured in
`deploy/kubernetes.json`; port-forward Keycloak on port 8081 as well as the
web service.

```bash
kubectl -n dispatchhub create configmap keycloak-realm --from-file=dispatchhub-realm.json=keycloak/dispatchhub-realm.json
kubectl -n dispatchhub create secret generic dispatchhub-secrets --from-env-file=deploy/k8s.local.env
kubectl apply -f deploy/kubernetes.json
kubectl -n dispatchhub wait --for=condition=complete job/database-bootstrap --timeout=5m
kubectl -n dispatchhub wait --for=condition=complete job/database-migrate --timeout=5m
kubectl -n dispatchhub get pods
kubectl -n dispatchhub port-forward service/web 8080:80
```

## Scope and checks

This is an enterprise architecture learning app for private environments.
OIDC bearer tokens and database-backed role checks protect API operations.
Before exposing it publicly, configure production-grade Keycloak storage,
TLS, authenticated broker connections, redacted logs, backups, and a
multi-replica data platform. Keep local demo services off public ports.

Run `npm ci && npm run build` for the UI. Install backend/requirements-dev.txt
and run `python -m unittest discover -s backend -p "test_*.py"` for the existing
DocuMind workflow tests. The live stack requires Docker or Kubernetes.


The live stack requires Docker or Kubernetes. Use fictional records when
demonstrating the dispatch workflows; SMS remains inactive until Twilio is
configured and a dispatcher records driver consent.

## Repair an existing Kafka volume

If Kafka reports an AccessDeniedException for bootstrap.checkpoint.tmp, run:

```bash
docker compose stop kafka worker
docker compose run --rm --no-deps --user 0:0 --entrypoint chown kafka -R 1000:1000 /tmp/kraft-combined-logs
docker compose up -d kafka worker
docker compose ps -a kafka worker
```

The ownership repair preserves Kafka data. The updated Compose stack performs
this step automatically before starting Kafka. An exited Kafka volume
initializer with status code 0 means its work succeeded.
## Availability and loading waves by SMS

The PostgreSQL schema adds availability requests, driver replies, wave capacity,
route-to-wave assignments, SMS consent, and an SMS outbox. Applying the updated
stack adds these tables to the existing volume at startup.

1. Update the source in your existing Codespace and rebuild with
   `docker compose up -d --build`. Keep your current .env and Compose project
   name to reuse the database volume.
2. In Dispatch Desk → Drivers, add the driver's international phone number.
   Enable **Record SMS consent** only after the driver has agreed to receive texts.
3. In **Availability and waves**, select drivers and a service date and click
   **Request availability**. Drivers can respond in **Driver Portal → My
   availability** using their existing ID and token. They can enter a start and
   end time or choose Unavailable. Both the SMS and the portal use depot local time
   for scheduling, and SMS is optional for the in-app workflow.
4. Create a loading wave with its zone, time window, and capacity. Assign the
   driver to a route first. In **Assign a route to a wave**, choose the wave and
   route. The API checks the route date, driver availability, and wave capacity.
5. Check **SMS activity**. Submitted means the provider accepted the request.
   It does not confirm delivery. Unknown outcomes require checking Twilio before
   sending again.

Configure these variables in the ignored .env file:

```dotenv
DRIVER_PORTAL_URL=https://your-driver-facing-host.example/driver
TWILIO_ACCOUNT_SID=
TWILIO_AUTH_TOKEN=
TWILIO_FROM_NUMBER=
```

Use an HTTPS Driver Portal URL the driver can access. A private Codespaces URL
requires authorized access. Keep this learning stack private and use your own
consented test phone and a suitable staging URL. An SMS includes a generic portal
link and never contains access tokens. Without Twilio credentials the worker
leaves queued texts unsent; the Driver Portal still works. The Kubernetes secret
can carry the same four optional settings. Provide them when creating or updating
the secret, then restart the operations and worker deployments.

This edition sends notification texts with links to the portal. Driver responses
are submitted in the portal. The app does not host a reply-SMS webhook or a
carrier-delivery callback.


## Dispatcher AI

Sign in as a dispatcher and open **Dispatcher AI**. The assistant is served by
DocuMind, which owns policy retrieval, model requests, feedback, and usage records.
Operations owns driver search, live route counts, wave capacity, and assignment
writes. DocuMind forwards the signed dispatcher credential to Operations, where
Operations independently authorizes the request. Each service uses its own
database role. The Worker continues to consume outbox events and send queued SMS.

| Workspace | What it does |
| --- | --- |
| Policy chat | Select a customer collection and ask a question. PostgreSQL ranks active passages with pgvector cosine distance and keyword matching. Responses stream with inspectable sources, and completed answers are checked for valid citation IDs. |
| Driver search | An OpenAI Agents SDK planner turns a question into supported filters. Operations validates the filters and runs a parameterized read-only query. |
| Assignment review | Operations ranks eligible driver and wave pairs by start time. Approval rechecks the route, driver, confirmed availability, and wave capacity in one transaction. Repeating the same approval reuses its receipt. |
| Daily report | Select a depot service date for a structured summary backed by route counts and wave utilization. |
| Workbook | Upload an XLSX with first-row headers. LangGraph runs a model planning step and then a local calculation. Supported requests include counts, sums, means, minima, maxima, and previews. Only the question and sheet and column names go to OpenAI. |
| Delivery image | Upload a PNG or JPEG for structured extraction. The selected image goes to OpenAI. The review output does not update a route. |
| AI usage | Review 30 days of model calls, failures, latency, tokens, and policy feedback. Optional pricing variables show estimated generation costs for the configured chat model. Estimates use configured list rates and exclude billing adjustments and embedding charges. |

Compose passes the existing `OPENAI_API_KEY` and `OPENAI_MODEL` to DocuMind.
Docker Compose gives shell variables precedence over the project’s `.env`.
If OpenAI reports `401 invalid_api_key` even though the project file contains a
working key, clear any stale shell override before recreating the AI services.
In PowerShell:

```powershell
Remove-Item Env:OPENAI_API_KEY -ErrorAction SilentlyContinue
docker compose up -d documind worker
```
The model must support the Responses API, structured output, and image inputs.
If OpenAI returns HTTP 401, check whether the key in the local `.env` is still
valid for its project before testing model features again. The Operations
assignment workflow runs independently of provider availability. The
`AI_INPUT_USD_PER_MILLION` and `AI_OUTPUT_USD_PER_MILLION` settings are optional.

### MCP and evaluation

Configure an MCP client's local stdio command as `python backend/dispatch_mcp.py`
from this directory using the backend Python environment. Supply
`OPERATIONS_API_URL=http://127.0.0.1:8080` and set
`DISPATCHHUB_ACCESS_TOKEN` to a short-lived dispatcher bearer token through the
client's secret environment. The server exposes daily counts and eligible pairs
and authorizes through Operations. The MCP client should be trusted with the
read access of the token.

From the same Python environment, set `DISPATCHHUB_ACCESS_TOKEN` and run
`python backend/evaluate.py --modes keyword hybrid`. Add `--generate` to run the
cited-answer path. The fixtures measure expected source and abstention matches.
Helpful and needs-review ratings are operator feedback. They do not measure
semantic correctness independently.

### Learning path through the implementation

- Start with the Responses API, structured output, and streaming in
  `backend/dispatcher_ai.py`.
  [OpenAI AI Application Development](https://developers.openai.com/tracks/ai-application-development),
  [OpenAI API Quickstart](https://developers.openai.com/api/docs/quickstart)
- Follow FastAPI dependencies and SQL validation in
  `backend/assistant_operations.py`.
  [FastAPI Tutorial](https://fastapi.tiangolo.com/tutorial/)
- Compare the workbook graph and the driver planner to study where orchestration,
  schema validation, and deterministic execution fit.
  [LangChain Academy](https://academy.langchain.com/),
  [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/)
- Review token usage and retrieval ranking, then relate model limits and
  embeddings to the underlying LLM concepts.
  [Hugging Face Learn](https://huggingface.co/learn),
  [pgvector](https://github.com/pgvector/pgvector)
- Inspect the read-only tool definitions in `backend/dispatch_mcp.py`.
  [MCP Documentation](https://modelcontextprotocol.io/)
