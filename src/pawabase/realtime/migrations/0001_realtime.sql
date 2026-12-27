CREATE SCHEMA realtime;
REVOKE ALL ON SCHEMA realtime FROM PUBLIC;

-- Who may do what on the channels a pattern names. A policy that is null follows `subscribe`.
CREATE TABLE realtime.channels (
  pattern text PRIMARY KEY, subscribe jsonb NOT NULL, publish jsonb NOT NULL, presence jsonb, history jsonb,
  keep int NOT NULL, keep_seconds int NOT NULL, description text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE realtime.messages (
  seq bigserial PRIMARY KEY, id text NOT NULL, channel text NOT NULL, event text NOT NULL, payload jsonb, sender text,
  sent_at timestamptz NOT NULL, until timestamptz NOT NULL
);
CREATE INDEX messages_of ON realtime.messages (channel, seq DESC);
CREATE INDEX messages_until ON realtime.messages (until);
