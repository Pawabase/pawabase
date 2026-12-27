-- who may replace a file, where that is not who may add one; and what pictures of a bucket may be asked for
ALTER TABLE files.buckets ADD COLUMN "update" jsonb, ADD COLUMN pictures jsonb NOT NULL DEFAULT '{}';
