//! Lets go of what is over: nothing here grows for ever.

use std::{
    sync::{Arc, Weak},
    time::Duration,
};

use kernel::{App, Result};

/// So many rows in one statement, so that none holds locks for long.
const AT_ONCE: u64 = 5_000;

/// Tables, and when a row in them is over.
const OLD: [(&str, &str); 9] = [
    ("codes", "expires_at < now() - interval '1 hour'"),
    ("sessions", "expires_at < now() - interval '1 day'"),
    ("sessions", "ended_at < now() - interval '1 day'"),
    ("refresh_tokens", "used_at < now() - interval '30 days'"),
    ("history", "at < now() - interval '90 days'"),
    ("org_audit", "created_at < now() - interval '365 days'"),
    ("org_invitations", "expires_at < now() - interval '30 days'"),
    ("admin_sessions", "expires_at < now()"),
    // a guest nobody can sign in as any more
    (
        "users",
        "anonymous AND created_at < now() - interval '30 days' AND NOT EXISTS (SELECT \
            1 FROM auth.sessions s WHERE s.user_id = users.id)",
    ),
];

/// Cleans up once an hour, for as long as the application is there.
pub fn sweep_hourly(app: &Arc<App>) {
    let app: Weak<App> = Arc::downgrade(app);
    tokio::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_secs(3600)).await;
            let Some(app) = app.upgrade() else { return };
            if let Err(error) = sweep(&app).await {
                tracing::warn!(error = error.message, "could not clean up after sign-ins");
            }
        }
    });
}

/// Goes through all of them once.
async fn sweep(app: &App) -> Result<()> {
    let client = app.db().await?;
    for (table, over) in OLD {
        let sql = format!(
            "DELETE FROM auth.{table} WHERE ctid = ANY(ARRAY(SELECT ctid FROM \
                auth.{table} WHERE {over} LIMIT {AT_ONCE}))"
        );
        while client.execute(&sql, &[]).await? == AT_ONCE {}
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    #[tokio::test]
    async fn only_what_is_over_goes() {
        let app = kernel::testing::app("auth_sweep", &[crate::MIGRATIONS]).await;
        let client = app.db().await.unwrap();
        client
            .batch_execute(
                "INSERT INTO auth.users (id, username, email, anonymous, created_at) \
                    VALUES ('old', 'a', NULL, true, now() - interval '40 days'), ('busy', 'b', \
                    NULL, true, now() - interval '40 days'), ('person', 'c', 'c@example.com', \
                    false, now() - interval '40 days'); INSERT INTO auth.sessions (id, user_id, \
                    method, aal, expires_at, token_until, ended_at) \
                    VALUES ('gone', 'person', '', '', now() - interval '2 days', now(), NULL), \
                    ('ended', 'person', '', '', now() + interval '1 day', now(), \
                    now() - interval '2 days'), ('live', 'busy', '', '', \
                    now() + interval '1 day', now(), NULL); INSERT INTO auth.refresh_tokens \
                    (hash, session_id, used_at) VALUES ('1', 'live', now() - interval '40 days'), \
                    ('2', 'live', now()), ('3', 'live', NULL); INSERT INTO auth.codes (id, \
                    purpose, expires_at) VALUES ('1', 'x', now() - interval '2 hours'), ('2', \
                    'x', now()); INSERT INTO auth.history (kind, at) \
                    VALUES ('x', now() - interval '91 days'), ('x', now())",
            )
            .await
            .unwrap();
        super::sweep(&app).await.unwrap();
        for (what, left) in [
            ("users", 2),
            ("sessions", 1),
            ("refresh_tokens", 2),
            ("codes", 1),
            ("history", 1),
        ] {
            let n: i64 = client
                .query_one(&format!("SELECT count(*) FROM auth.{what}"), &[])
                .await
                .unwrap()
                .get(0);
            assert_eq!(n, left, "{what}");
        }
    }
}
