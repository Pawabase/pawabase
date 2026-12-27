CREATE SCHEMA control;
-- Every request. Not in the write-ahead log: it is written all the time, and losing it when Postgres crashes loses nothing anyone made
CREATE UNLOGGED TABLE control.requests (
  id bigserial PRIMARY KEY, at timestamptz NOT NULL, request text NOT NULL, method text NOT NULL, path text NOT NULL, service text NOT NULL,
  status int NOT NULL, ms int NOT NULL, ip text, actor text, agent text, error text
);
CREATE INDEX requests_at ON control.requests (at);
CREATE INDEX requests_wrong ON control.requests (id DESC) WHERE status >= 400;
CREATE INDEX requests_service ON control.requests (service, id DESC);
CREATE TABLE control.minutes (minute timestamptz PRIMARY KEY, count bigint NOT NULL, errors bigint NOT NULL, ms bigint NOT NULL);
