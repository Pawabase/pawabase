-- The other files of a function, beside `source`, its main one: {"lib/mail.ts": "..."}
ALTER TABLE fn.versions ADD COLUMN files jsonb NOT NULL DEFAULT '{}';
