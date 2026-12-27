CREATE SCHEMA mail;
REVOKE ALL ON SCHEMA mail FROM PUBLIC;
-- Everything sent, waiting or held back, with what it said. Sign-in mail is without its text: that holds a link or a code
CREATE TABLE mail.messages (
  id text PRIMARY KEY, "to" text[] NOT NULL, subject text NOT NULL DEFAULT '', template text, source text NOT NULL DEFAULT 'api',
  status text NOT NULL CHECK (status IN ('queued', 'scheduled', 'sending', 'sent', 'suppressed', 'canceled', 'failed', 'delivered', 'bounced', 'complained')),
  from_email text, reply_to text, cc text[], bcc text[], html text, "text" text, data jsonb, attachments jsonb,
  message_id text, error text, provider_response jsonb, attempts int NOT NULL DEFAULT 0, retry_of text,
  scheduled_at timestamptz, sent_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX messages_created ON mail.messages (created_at);
CREATE INDEX messages_status ON mail.messages (status, id DESC);
CREATE INDEX messages_theirs ON mail.messages (message_id) WHERE message_id IS NOT NULL;
CREATE INDEX messages_template ON mail.messages (template, id DESC) WHERE template IS NOT NULL;
-- subject, html and text are what sending uses; what is written in Studio waits in draft until it is published
CREATE TABLE mail.templates (
  id text PRIMARY KEY, name text NOT NULL UNIQUE, description text NOT NULL DEFAULT '', subject text NOT NULL DEFAULT '', preheader text NOT NULL DEFAULT '', html text NOT NULL DEFAULT '', "text" text NOT NULL DEFAULT '', design jsonb, draft jsonb,
  status text NOT NULL DEFAULT 'published' CHECK (status IN ('draft', 'published', 'archived')), category text NOT NULL DEFAULT '', tags jsonb NOT NULL DEFAULT '[]', folder text NOT NULL DEFAULT '', favorite boolean NOT NULL DEFAULT false, variables jsonb NOT NULL DEFAULT '[]',
  published_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE mail.versions (
  id text PRIMARY KEY, template text NOT NULL REFERENCES mail.templates (id) ON DELETE CASCADE, number int NOT NULL, subject text NOT NULL, preheader text NOT NULL, html text NOT NULL, "text" text NOT NULL, design jsonb, note text NOT NULL DEFAULT '', created_at timestamptz NOT NULL DEFAULT now(), UNIQUE (template, number)
);
CREATE TABLE mail.kit (one boolean PRIMARY KEY DEFAULT true CHECK (one), brand jsonb NOT NULL, palettes jsonb NOT NULL, blocks jsonb NOT NULL, folders jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE mail.provider (one boolean PRIMARY KEY DEFAULT true CHECK (one), sealed bytea NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());
