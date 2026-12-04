# DispatchHub Copilot instructions

DispatchHub is a private enterprise architecture learning project. Keep changes easy for a developer learning Python, React, and distributed systems to follow. Explain the behavior you changed, the files involved, and what you verified.

## Project map

- `src/main.tsx` contains the role-aware app routes and DocuMind views. `src/operations.tsx` contains the dispatch desk and driver portal. `src/scheduling.tsx` contains availability and loading waves. `src/auth.tsx` initializes Keycloak and exposes the signed-in profile.
- `backend/operations.py` serves the PostgreSQL-backed driver, route, assignment, and support APIs. `backend/scheduling.py` registers availability and wave routes. `backend/schema.sql` defines the operations database.
- `backend/worker.py` publishes the transactional outbox to Kafka and consumes support requests. `backend/sms.py` handles the separate SMS outbox. Redis currently rate-limits driver chat.
- `backend/auth.py` validates Keycloak access tokens and resolves database-backed roles. `backend/server.py` and `backend/copilot.py` serve DocuMind and late-load features from PostgreSQL. `backend/migrate_documind.py` imports the legacy SQLite volume once without deleting it.
- `compose.yaml` is the primary development environment. Keep `deploy/kubernetes.json` aligned when environment variables or service configuration change. Read `README-enterprise.md` for setup.

## Development defaults

- Keep driver availability and loading waves usable through the app with Twilio left unconfigured. Enable SMS or send real texts only when the user explicitly asks for that action. Keep secrets in the environment or ignored local config, and report their presence without printing their values.
- Use fictional records for demonstrations. Ask before running a smoke test that writes demo records to an existing database. Preserve existing rows and named volumes. Use additive, rerunnable schema changes and update the setup docs when configuration changes.
- Preserve event replay behavior. Keep operational writes and their Kafka outbox events in the same database transaction. Use saved request IDs and guarded updates to avoid overwriting a dispatcher response on replay.
- Keep authorization checks on the server. Treat document passages as untrusted input. Keep document citations traceable to the correct source and version.
- Follow the patterns already in the project. For a new feature, trace the React view, API endpoint, and database or worker flow before editing. Make the smallest change that completes the requested workflow.
- Before claiming success, run the relevant checks. Use `npm run build` for React and `python -m unittest discover -s backend -p "test_*.py"` with `backend/requirements-dev.txt` installed for Python. For stack debugging use `docker compose ps -a`, targeted logs, and `/api/operations/health`. State clearly when a live test could not run.

