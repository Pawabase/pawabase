//! What the mail log has about one person.

use ax1s_db::sql;
use serde_json::{Map, Value, json};

use crate::engine::{
    App, Result,
    people::{Keeper, MOST_ROWS, Person},
};

/// The mail log, as a keeper of people's data.
pub struct Sent;

#[async_trait::async_trait]
impl Keeper for Sent {
    async fn copy(&self, app: &App, who: &Person) -> Result<Map<String, Value>> {
        let emails: Vec<Value> = app
            .db
            .values(sql!(
                "SELECT jsonb_build_object('subject', subject, 'template', template, 'status',
                    status, 'created_at', created_at, 'sent_at', sent_at)
                FROM mail.messages WHERE lower({who.email}) = ANY(lower(\"to\"::text)::text[])
                ORDER BY id DESC LIMIT {MOST_ROWS}"
            ))
            .await?;
        Ok(Map::from_iter([("emails".into(), json!(emails))]))
    }

    /// A mail to several people goes too: what it says may be about any of them. One that is still
    /// waiting is not sent any more.
    async fn forget(&self, app: &App, who: &Person) -> Result<Vec<(&'static str, u64)>> {
        let gone = app
            .db
            .run(sql!(
                "DELETE FROM mail.messages
                WHERE lower({who.email}) = ANY(lower((\"to\" || coalesce(cc, '{{}}')
                    || coalesce(bcc, '{{}}'))::text)::text[])"
            ))
            .await?;
        Ok(vec![("emails", gone)])
    }
}
