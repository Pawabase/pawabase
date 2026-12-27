-- The month so far, from what the log counted before usage had a table of its own
INSERT INTO pb.usage (month, meter, n)
SELECT date_trunc('month', now() AT TIME ZONE 'UTC')::date, m.meter, coalesce(m.n, 0)::bigint FROM
  (SELECT sum(n) AS requests, sum(bytes_out) AS traffic FROM control.sums WHERE bucket >= date_trunc('month', now(), 'UTC')) s,
  LATERAL (VALUES ('requests', s.requests), ('traffic', s.traffic)) m (meter, n)
ON CONFLICT DO NOTHING;
