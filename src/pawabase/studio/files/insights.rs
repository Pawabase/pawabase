//! How much is stored, where, of what kind, and how that grew.

use crate::engine::Result;
use serde_json::Value;

use crate::studio::client::Studio;

/// One statement reads it all, so the numbers on the page belong together.
pub async fn insights(studio: &Studio) -> Result<Value> {
    let kind = "CASE WHEN o.content_type LIKE 'image/%' THEN 'Images' WHEN \
             o.content_type LIKE 'video/%' THEN 'Video' WHEN o.content_type LIKE 'audio/%' \
             THEN 'Audio' WHEN o.content_type = 'application/pdf' OR o.content_type LIKE \
             'text/%' OR o.content_type LIKE '%document%' THEN 'Documents' ELSE 'Other' END";
    let sql = format!(
        "SELECT jsonb_build_object('bytes', (SELECT \
             coalesce(sum(size), 0) FROM files.objects), 'files', (SELECT count(*) FROM \
             files.objects), 'complete', true,
        'buckets', (SELECT coalesce(jsonb_agg(x ORDER BY (x->>'bytes')::bigint DESC), \
             '[]') FROM (SELECT jsonb_build_object('name', b.name, 'public', b.public, \
             'files', count(o.name), 'bytes', coalesce(sum(o.size), 0), 'last_added', \
             max(o.created_at)) x FROM files.buckets b LEFT JOIN files.objects o ON o.bucket = \
             b.name GROUP BY b.name) y),
        'kinds', (SELECT coalesce(jsonb_agg(jsonb_build_object('kind', k, 'files', n, \
             'bytes', size) ORDER BY size DESC), '[]') FROM (SELECT {kind} k, count(*) n, \
             sum(o.size) size FROM files.objects o GROUP BY 1) y),
        'largest', (SELECT coalesce(jsonb_agg(x), '[]') FROM (SELECT \
             jsonb_build_object('bucket', bucket, 'key', name, 'size', size, 'content_type', \
             content_type, 'modified', extract(epoch FROM updated_at)::float8) x FROM \
             files.objects ORDER BY size DESC LIMIT 10) y),
        'added', (SELECT jsonb_agg(jsonb_build_object('t', d, 'files', coalesce(n, 0), \
             'bytes', coalesce(size, 0)) ORDER BY d) FROM generate_series(date_trunc('day', \
             now()) - interval '29 days', date_trunc('day', now()), interval '1 day') d
            LEFT JOIN (SELECT date_trunc('day', created_at) at, count(*) n, sum(size) \
             size FROM files.objects WHERE created_at >= date_trunc('day', now()) - interval \
             '29 days' GROUP BY 1) a ON a.at = d))"
    );
    Ok(studio.row(&sql, &[]).await?.unwrap_or_default())
}
