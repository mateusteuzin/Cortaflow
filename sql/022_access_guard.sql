-- New, server-only tables. No updates to existing users or appointments.
CREATE SCHEMA IF NOT EXISTS cf_guard;
REVOKE ALL ON SCHEMA cf_guard FROM PUBLIC;
CREATE TABLE IF NOT EXISTS cf_guard.factors (
    user_id integer PRIMARY KEY REFERENCES public.usuarios(id) ON DELETE CASCADE,
    seed text NOT NULL,
    last_step bigint NOT NULL,
    recovery text[] NOT NULL,
    challenge text UNIQUE,
    expires_at timestamptz,
    challenge_version integer,
    attempts integer NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS cf_guard.limits (
    bucket text PRIMARY KEY,
    hits integer NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS guard_expiry ON cf_guard.limits(expires_at);
REVOKE ALL ON ALL TABLES IN SCHEMA cf_guard FROM PUBLIC;
ALTER TABLE cf_guard.factors ENABLE ROW LEVEL SECURITY;
ALTER TABLE cf_guard.limits ENABLE ROW LEVEL SECURITY;
