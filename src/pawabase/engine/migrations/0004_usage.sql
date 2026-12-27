-- What a project used each month, for its plan. It only grows, and does not depend on how long logs are kept
CREATE TABLE pb.usage (month date NOT NULL, meter text NOT NULL, n bigint NOT NULL DEFAULT 0, PRIMARY KEY (month, meter));
