CREATE TABLE IF NOT EXISTS worker_processed_events (
  event_id uuid PRIMARY KEY,
  kind text NOT NULL,
  topic text NOT NULL,
  processed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS service_migrations (
  name text PRIMARY KEY,
  completed_at timestamptz NOT NULL DEFAULT now()
);
