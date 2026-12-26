//! Who is signed in now, and every try to sign in.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::request::{Asked, asked};

/// A session that still works.
pub const OPEN: &str = "s.ended_at IS NULL AND s.expires_at > now()";

/// The open sessions, the one that was used last first.
pub async fn list(studio: &Studio) -> Result<Value> {
    Ok(json!({
        "data": studio.rows(&format!("SELECT jsonb_build_object('id', s.id, 'user_id', u.id, \
                 'email', u.email, 'user_agent', s.user_agent, 'ip', s.ip, 'method', s.method, \
                 'aal', s.aal, 'org', o.slug, 'created_at', s.created_at, 'last_refreshed_at', \
             s.refreshed_at)
            FROM auth.sessions s JOIN auth.users u ON u.id = s.user_id LEFT JOIN \
                 auth.orgs o ON o.id = s.org_id WHERE {OPEN} ORDER BY s.refreshed_at DESC LIMIT \
                 500"), &[]).await?
    }))
}

/// The latest that happened around signing in: every try, and why the failed ones failed.
pub async fn events(studio: &Studio, query: &Asked) -> Result<Value> {
    Ok(json!({
        "data": studio
            .rows(
                "SELECT jsonb_build_object('id', h.id, 'at', h.at, \
                 'created_at', h.at, 'kind', h.kind, 'method', h.method, 'email', h.email, \
                 'user_id', h.user_id, 'success', h.success, 'reason', h.reason, 'ip', h.ip, \
             'user_agent', h.user_agent)
            FROM auth.history h WHERE ($1 = '' OR h.success = ($1 <> 'true')) ORDER BY \
                 h.id DESC LIMIT 200",
                &[&asked(query, "failed").unwrap_or("")],
            )
            .await?
    }))
}

/// Ends one session; its token stops working now.
///
/// A token is good by itself until it runs out, so every server is told not to take this one for as long as that would still be. With `person`, the session has
/// to be theirs.
pub async fn end(studio: &Studio, person: Option<&str>, id: &str) -> Result<()> {
    let row = studio
        .db()
        .await?
        .query_opt(
            "UPDATE auth.sessions SET ended_at = now() WHERE id = $1 AND \
             ($2::text IS NULL OR user_id = $2) AND ended_at IS NULL RETURNING greatest(0, \
             extract(epoch FROM token_until - now()))::bigint, user_id",
            &[&id, &person],
        )
        .await?
        .ok_or_else(|| Error::not_found("That session is over already."))?;
    studio
        .app
        .end_sessions(&[id.to_owned()], row.get(0))
        .await?;
    studio
        .audit("session.ended", row.get(1), json!({"session": id}))
        .await
}
