-- Moves from another service. `sealed` opens the other project, and goes when the move is done
CREATE TABLE studio.imports (
  id text PRIMARY KEY, source text NOT NULL, project text NOT NULL, sealed bytea, plan jsonb NOT NULL, parts text[] NOT NULL DEFAULT '{}',
  state text NOT NULL DEFAULT 'ready' CHECK (state IN ('ready', 'queued', 'running', 'done', 'failed', 'cancelled')),
  -- how far it is, so that it goes on where it was after a restart
  step int NOT NULL DEFAULT 0, place jsonb, made boolean NOT NULL DEFAULT false,
  progress json NOT NULL DEFAULT '{}', results jsonb NOT NULL DEFAULT '{}', error text,
  created_by text, created_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz, finished_at timestamptz
);
