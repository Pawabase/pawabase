-- a run that was started by hand from an earlier one knows which
ALTER TABLE pb.jobs ADD COLUMN again_of text, ADD COLUMN by_hand boolean NOT NULL DEFAULT false;
CREATE INDEX jobs_again ON pb.jobs (again_of) WHERE again_of IS NOT NULL;
CREATE INDEX jobs_event ON pb.jobs (event_id) WHERE event_id IS NOT NULL;
