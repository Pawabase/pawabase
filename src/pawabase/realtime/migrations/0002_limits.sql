-- what one channel of a rule may hold; 0 is no limit of its own
ALTER TABLE realtime.channels ADD COLUMN most int NOT NULL DEFAULT 0, ADD COLUMN rate int NOT NULL DEFAULT 0, ADD COLUMN max_bytes int NOT NULL DEFAULT 0;
