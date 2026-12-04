# DispatchHub Enterprise Lab

A React dispatch desk and driver portal backed by Python services. Plan a route,
assign an active driver, record delivery attempts, and handle driver questions.
The operations database is PostgreSQL with pgvector. Kafka carries events from
a transactional outbox, Redis rate-limits chat submissions, and an independent
worker handles support questions. A self-hosted Keycloak realm authenticates
users; PostgreSQL maps verified identities to dispatcher or driver roles.
DocuMind and operations data share PostgreSQL. Existing DocuMind records are
imported once from the previous SQLite volume, which remains untouched.
The frontend is written in TypeScript; TanStack Query manages API data loading,
caching, and updates, while React state is used for local form and view state.

## Start with Docker Compose

Run these commands from a terminal with Docker Engine and Compose available.
In Codespaces, forward port 8080 privately. On your computer, open
http://localhost:8080.

```bash
cp .env.example .env
```

Set `KEYCLOAK_ADMIN_PASSWORD` to a strong local development password and set
`DISPATCHER_EMAIL` to the email address that will own the dispatcher account.
The optional `OPENAI_API_KEY` enables generated document answers; dispatch and
driver workflows work without it. Do not commit `.env` or use these local
development settings on a public deployment.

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

## Database and migration

The PostgreSQL schema is additive and initializes automatically. On startup,
DocuMind checks the mounted legacy SQLite volume, copies its documents,
passages, loads, cases, audit history, and metrics in one repeat-safe
transaction, then records that the import completed. The old named volume is
mounted read-only and is never deleted. If the SQLite database is absent, the
existing fictional DocuMind sample records are seeded in PostgreSQL.

Operations creates the schema and fictional field guide on startup. The
PostgreSQL volume persists drivers, routes, assignments, outbox events,
availability, waves, and DocuMind data. Connect to inspect the database:

```bash
docker compose exec postgres psql -U dispatch -d dispatch
```

Try these read-only SQL statements:

```sql
SELECT id, name, driver_id, status, next_stop FROM delivery_routes;
SELECT kind, route_id, created_at FROM delivery_events ORDER BY created_at;
SELECT kind, published_at FROM dispatch_outbox ORDER BY created_at;
SELECT route_id, status, mode FROM support_messages;
```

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

Create the realm ConfigMap and `deploy/k8s.local.env` with `DATABASE_URL`,
`POSTGRES_PASSWORD`, `DISPATCHER_EMAIL`, `KEYCLOAK_ADMIN_PASSWORD`, and
optionally `OPENAI_API_KEY`. The local Keycloak endpoints are configured in
`deploy/kubernetes.json`; port-forward Keycloak on port 8081 as well as the
web service.

```bash
kubectl -n dispatchhub create configmap keycloak-realm --from-file=dispatchhub-realm.json=keycloak/dispatchhub-realm.json
kubectl -n dispatchhub create secret generic dispatchhub-secrets --from-env-file=deploy/k8s.local.env
kubectl apply -f deploy/kubernetes.json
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

