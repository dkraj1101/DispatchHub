CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS drivers (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, name text NOT NULL,
  phone text NOT NULL DEFAULT '', active boolean NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS delivery_routes (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, name text NOT NULL,
  service_date date NOT NULL, stops jsonb NOT NULL, status text NOT NULL DEFAULT 'planned'
  CHECK (status IN ('planned','assigned','in_progress','completed')),
  driver_id bigint REFERENCES drivers(id), next_stop integer NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_route_per_driver_day
  ON delivery_routes(driver_id,service_date) WHERE status IN ('assigned','in_progress');
CREATE TABLE IF NOT EXISTS delivery_events (
  id uuid PRIMARY KEY, route_id bigint NOT NULL REFERENCES delivery_routes(id),
  kind text NOT NULL, details jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS support_messages (
  id uuid PRIMARY KEY, route_id bigint NOT NULL REFERENCES delivery_routes(id),
  driver_id bigint NOT NULL REFERENCES drivers(id), question text NOT NULL, status text NOT NULL DEFAULT 'queued',
  answer text, sources jsonb NOT NULL DEFAULT '[]', mode text, created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (status IN ('queued','answered','escalated','resolved'))
);
CREATE TABLE IF NOT EXISTS dispatch_outbox (
  id uuid PRIMARY KEY, route_id bigint NOT NULL, kind text NOT NULL,
  published_at timestamptz, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS driver_policy_chunks (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, document text NOT NULL, page integer NOT NULL,
  passage text NOT NULL, version integer NOT NULL DEFAULT 1,
  search_tokens tsvector GENERATED ALWAYS AS (to_tsvector('english', passage)) STORED,
  embedding vector(1536), embedding_model text, UNIQUE(document,page,version)
);
CREATE INDEX IF NOT EXISTS support_route_history ON support_messages(route_id,created_at);
CREATE INDEX IF NOT EXISTS driver_policy_search ON driver_policy_chunks USING gin(search_tokens);
INSERT INTO driver_policy_chunks(document,page,passage) VALUES
 ('Delivery Field Guide',1,'If a recipient is absent or an address is inaccessible, record the attempted delivery, keep the package secure, and contact dispatch before marking it delivered.'),
 ('Delivery Field Guide',2,'If a package is damaged, keep the package secure, record the damage in the delivery notes, and notify dispatch. Follow dispatcher instructions before handing over a damaged package.'),
 ('Delivery Field Guide',3,'If a vehicle breakdown or safety issue interrupts delivery, stop in a safe place when possible. For immediate danger, contact local emergency services. Contact dispatch when it is safe and share the route ID.'),
 ('Delivery Field Guide',4,'If an address does not match the shipping label, pause the delivery and ask dispatch to verify the destination. Record the discrepancy in your delivery notes.')
ON CONFLICT DO NOTHING;


ALTER TABLE drivers ADD COLUMN IF NOT EXISTS sms_opt_in boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS driver_availability (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  driver_id bigint NOT NULL REFERENCES drivers(id), service_date date NOT NULL,
  status text NOT NULL DEFAULT 'requested' CHECK (status IN ('requested','available','unavailable')),
  starts_at time, ends_at time, responded_at timestamptz,
  UNIQUE(driver_id,service_date),
  CHECK ((status='available' AND starts_at IS NOT NULL AND ends_at IS NOT NULL AND starts_at<ends_at)
    OR (status IN ('requested','unavailable') AND starts_at IS NULL AND ends_at IS NULL))
);
CREATE TABLE IF NOT EXISTS loading_waves (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, service_date date NOT NULL,
  zone text NOT NULL, starts_at time NOT NULL, ends_at time NOT NULL,
  capacity integer NOT NULL CHECK (capacity BETWEEN 1 AND 100),
  CHECK (starts_at<ends_at), UNIQUE(service_date,zone,starts_at)
);
CREATE TABLE IF NOT EXISTS loading_wave_assignments (
  route_id bigint PRIMARY KEY REFERENCES delivery_routes(id),
  driver_id bigint NOT NULL REFERENCES drivers(id), wave_id bigint NOT NULL REFERENCES loading_waves(id),
  assigned_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS loading_wave_members ON loading_wave_assignments(wave_id);
CREATE TABLE IF NOT EXISTS driver_sms_outbox (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  driver_id bigint NOT NULL REFERENCES drivers(id),
  recipient text NOT NULL, body text NOT NULL, purpose text NOT NULL,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','sending','submitted','failed','unknown')),
  provider_id text, error_code text,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS driver_sms_pending ON driver_sms_outbox(id) WHERE status='queued';

ALTER TABLE drivers ADD COLUMN IF NOT EXISTS email text NOT NULL DEFAULT '';
ALTER TABLE drivers ADD COLUMN IF NOT EXISTS age smallint
  CHECK (age IS NULL OR age BETWEEN 0 AND 130);
CREATE UNIQUE INDEX IF NOT EXISTS drivers_email_unique
  ON drivers(lower(email)) WHERE email <> '';

CREATE TABLE IF NOT EXISTS app_users (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  oidc_subject text NOT NULL UNIQUE,
  email text NOT NULL UNIQUE,
  role text NOT NULL CHECK (role IN ('dispatcher','driver')),
  driver_id bigint UNIQUE REFERENCES drivers(id),
  name text NOT NULL,
  phone text NOT NULL DEFAULT '',
  age smallint CHECK (age IS NULL OR age BETWEEN 0 AND 130),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((role='driver' AND driver_id IS NOT NULL) OR (role='dispatcher' AND driver_id IS NULL))
);

CREATE TABLE IF NOT EXISTS copilot_documents (
  id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  customer text NOT NULL, title text NOT NULL,
  version integer NOT NULL CHECK (version > 0),
  active boolean NOT NULL,
  UNIQUE(customer,title,version)
);
CREATE TABLE IF NOT EXISTS copilot_chunks (
  id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  document_id bigint NOT NULL REFERENCES copilot_documents(id),
  page integer NOT NULL CHECK (page > 0),
  excerpt text NOT NULL,
  embedding text,
  embedding_model text,
  UNIQUE(document_id,page,id)
);
CREATE INDEX IF NOT EXISTS copilot_chunks_document ON copilot_chunks(document_id);
CREATE TABLE IF NOT EXISTS copilot_loads (
  id text PRIMARY KEY, customer text NOT NULL, appointment text NOT NULL
);
CREATE TABLE IF NOT EXISTS copilot_cases (
  id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  status text NOT NULL, data jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS copilot_audit (
  id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  case_id bigint NOT NULL REFERENCES copilot_cases(id),
  event text NOT NULL, actor text NOT NULL, recorded_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS copilot_audit_case ON copilot_audit(case_id,id);
CREATE TABLE IF NOT EXISTS copilot_metrics (
  id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  operation text NOT NULL, mode text NOT NULL, elapsed_ms integer NOT NULL,
  retrieved_ids jsonb NOT NULL, tokens integer, recorded_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS copilot_migrations (
  name text PRIMARY KEY, completed_at timestamptz NOT NULL DEFAULT now()
);

