//! How signing in goes for everyone together.

use std::time::Duration;

use chrono::Utc;
use kernel::Result;
use serde_json::{Value, json};

use crate::client::Studio;

/// Sign-ins and failures over the last `minutes`, beside the same time before: by method, by reason, by address and by hour.
///
/// Addresses are the ones with failures, the most first, with how many accounts each tried: one that tries many is guessing.
pub async fn insights(studio: &Studio, minutes: i64) -> Result<Value> {
    let step = [
        (15, 60),
        (60, 120),
        (360, 600),
        (1440, 1800),
        (10_080, 21_600),
        (20_160, 43_200),
    ]
    .into_iter()
    .find(|(upto, _)| minutes <= *upto)
    .map_or(86_400, |(_, step)| step);
    let now = Utc::now();
    let ago = |n: i64| now - Duration::from_secs((minutes * 60 * n) as u64);
    let sums = "SELECT jsonb_build_object('sign_ins', count(*) FILTER \
             (WHERE success), 'failures', count(*) FILTER (WHERE NOT success), 'people', \
             count(DISTINCT user_id) FILTER (WHERE success), 'new_users', (SELECT count(*) \
             FROM auth.users WHERE created_at >= $1 AND created_at < $2)) FROM auth.history \
             WHERE kind = 'sign_in' AND at >= $1 AND at < $2";
    let series = "SELECT jsonb_build_object('t', to_timestamp(p), 'sign_ins', \
             coalesce(h.ok, 0), 'failures', coalesce(h.bad, 0), 'new_users', coalesce(n.n, 0)) \
             FROM generate_series((extract(epoch FROM $1::timestamptz)::bigint / $2) * $2, \
             extract(epoch FROM now())::bigint, $2) p
        LEFT JOIN (SELECT (extract(epoch FROM at)::bigint / $2) * $2 AS t, count(*) \
             FILTER (WHERE success) ok, count(*) FILTER (WHERE NOT success) bad FROM \
             auth.history WHERE kind = 'sign_in' AND at >= $1 GROUP BY 1) h ON h.t = p
        LEFT JOIN (SELECT (extract(epoch FROM created_at)::bigint / $2) * $2 AS t, \
             count(*) n FROM auth.users WHERE created_at >= $1 GROUP BY 1) n ON n.t = p ORDER \
             BY p";
    let since = ago(1);
    Ok(json!({
        "window_minutes": minutes,
        "step_seconds": step,
        "totals": studio.row(sums, &[&since, &now]).await?,
        "previous": studio.row(sums, &[&ago(2), &since]).await?,
        "series": studio.rows(series, &[&since, &(step as i64)]).await?,
        "methods": studio.rows("SELECT jsonb_build_object('method', method, 'sign_ins', \
                 count(*) FILTER (WHERE success), 'failures', count(*) FILTER (WHERE NOT success), \
                 'people', count(DISTINCT user_id) FILTER (WHERE success)) FROM auth.history WHERE \
                 kind = 'sign_in' AND at >= $1 GROUP BY method ORDER BY count(*) FILTER (WHERE \
                 success) DESC, method", &[&since]).await?,
        "reasons": studio
            .rows(
                "SELECT jsonb_build_object('reason', coalesce(reason, kind), \
                 'n', count(*)) FROM auth.history WHERE NOT success AND at >= $1 GROUP BY \
                 coalesce(reason, kind) ORDER BY count(*) DESC LIMIT 8",
                &[&since],
            )
            .await?,
        "addresses": studio.rows("SELECT jsonb_build_object('ip', ip, 'failures', count(*) \
                 FILTER (WHERE NOT success), 'sign_ins', count(*) FILTER (WHERE success), \
                 'accounts', count(DISTINCT email) FILTER (WHERE NOT success), 'last', max(at)) \
                 FROM auth.history WHERE kind = 'sign_in' AND ip IS NOT NULL AND at >= $1 GROUP BY \
                 ip HAVING count(*) FILTER (WHERE NOT success) > 0 ORDER BY count(*) FILTER (WHERE \
                 NOT success) DESC LIMIT 8", &[&since]).await?,
        "hours": studio.rows("SELECT jsonb_build_object('t', date_trunc('hour', at), 'n', \
                 count(*)) FROM auth.history WHERE kind = 'sign_in' AND success AND at >= $1 GROUP \
                 BY date_trunc('hour', at) ORDER BY date_trunc('hour', at)", &[&since]).await?
    }))
}

/// The numbers at the top of the page: people, and the last day.
pub async fn stats(studio: &Studio) -> Result<Value> {
    Ok(studio
        .row(
            "SELECT jsonb_build_object('users', (SELECT count(*) FROM \
             auth.users), 'verified', (SELECT count(*) FROM auth.users WHERE email_verified_at \
             IS NOT NULL),
            'mfa', (SELECT count(DISTINCT user_id) FROM auth.mfa_factors WHERE \
             confirmed_at IS NOT NULL), 'disabled', (SELECT count(*) FROM auth.users WHERE \
             blocked_at IS NOT NULL),
            'signups_24h', (SELECT count(*) FROM auth.users WHERE created_at > now() - \
             interval '1 day'), 'organizations', (SELECT count(*) FROM auth.orgs),
            'sign_ins_24h', (SELECT count(*) FROM auth.history WHERE kind = 'sign_in' \
             AND success AND at > now() - interval '1 day'), 'failures_24h', (SELECT count(*) \
             FROM auth.history WHERE kind = 'sign_in' AND NOT success AND at > now() - \
             interval '1 day'),
            'providers', (SELECT coalesce(jsonb_agg(jsonb_build_object('provider', \
             provider, 'users', n) ORDER BY n DESC), '[]') FROM (SELECT provider, count(*) n \
             FROM auth.identities GROUP BY 1) x))",
            &[],
        )
        .await?
        .unwrap_or_default())
}
