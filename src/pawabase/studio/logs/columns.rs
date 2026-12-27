//! Requests and lines as the pages show them, one after the other in the same list.

/// The requests as Studio knows them.
pub const REQUESTS: &str = "(SELECT id, at AS ts, request AS request_id, CASE service \
             WHEN 'data' THEN 'tablo' WHEN 'auth' THEN 'idhub' WHEN 'files' THEN 'storage_api' \
             WHEN 'functions' THEN 'functions' WHEN 'realtime' THEN 'realtime' WHEN 'mail' \
             THEN 'mail' ELSE 'control' END AS service,
  method, path, route, status, us AS duration_us, ip, country, key_id, role, user_id, \
             actor, agent AS ua, error, bytes_in, bytes_out, notes FROM control.requests)";
/// A request in the list.
pub const SHOWN: &str = "jsonb_build_object('id', id, 'kind', 'request', 'ts', ts, \
             'source', service, 'service', service, 'level', CASE WHEN status >= 500 THEN \
             'error' WHEN status >= 400 THEN 'warning' ELSE 'info' END, 'request_id', \
             request_id, 'method', method, 'path', path, 'route', route, 'status', status,
  'duration_us', duration_us, 'duration_ms', round(duration_us / 1000.0, 2), \
             'origin_ms', NULL, 'ip', ip, 'country', country, 'key_id', key_id, 'role', role, \
             'user_id', user_id, 'actor', actor, 'ua', ua, 'error', error, 'bytes_in', \
             bytes_in, 'bytes_out', bytes_out)";
/// A line in the list. One that has an action is something a part of the server did, not something somebody logged.
pub const LINE: &str = "jsonb_build_object('id', id, 'kind', CASE WHEN action IS \
             NULL THEN 'log' ELSE 'action' END, 'ts', ts, 'source', source, 'level', level, \
             'message', message, 'request_id', request_id, 'user_id', user_id, 'role', role, \
             'action', action, 'fields', fields)";
