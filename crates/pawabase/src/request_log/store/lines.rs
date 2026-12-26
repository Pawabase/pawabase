//! What the parts and people's functions wrote.

use deadpool_postgres::GenericClient;
use kernel::{Result, trace};

use super::column;
use crate::request_log::naming::known_as;

pub async fn lines(client: &impl GenericClient, said: &[trace::Line]) -> Result<()> {
    if said.is_empty() {
        return Ok(());
    }
    let statement = client
        .prepare_cached(
            "INSERT INTO control.lines (ts, source, level, message, request_id, user_id, action,
                fields)
            SELECT * FROM unnest($1::timestamptz[], $2::text[], $3::text[], $4::text[],
                $5::text[], $6::text[], $7::text[], $8::jsonb[])",
        )
        .await?;
    client
        .execute(
            &statement,
            &[
                &column!(said, |line| line.ts),
                &column!(said, |line| part(&line.source)),
                &column!(said, |line| line.level),
                &column!(said, |line| &line.message),
                &column!(said, |line| line.request.as_deref()),
                &column!(said, |line| line.user.as_deref()),
                &column!(said, |line| line.action.as_deref()),
                &column!(said, |line| Some(&line.fields)
                    .filter(|fields| !fields.is_null())),
            ],
        )
        .await?;
    Ok(())
}

/// A part of the server gets the name Studio knows it by. Anything else, such as the name of a
/// function, stays as it is.
pub(super) fn part(source: &str) -> &str {
    if matches!(
        source,
        "data" | "auth" | "files" | "functions" | "realtime" | "mail" | "control"
    ) {
        known_as(source)
    } else {
        source
    }
}
