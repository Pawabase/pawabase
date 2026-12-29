//! What is kept about one person, in every part: to hand it over, and to forget it.
//!
//! Parts do not know each other's tables. Each that keeps something about people adds a [`Keeper`]
//! to [`App::people`], and the sign-in part asks all of them.

use std::sync::{Arc, RwLock};

use ax1s_db::sql;
use serde_json::{Map, Value, json};

use crate::engine::{App, Result};

/// The most rows of one kind that are handed over.
pub const MOST_ROWS: i64 = 5000;

/// Who it is about. A guest has no address.
#[derive(Clone, Debug)]
pub struct Person {
    pub id: String,
    pub email: Option<String>,
}

/// Something that keeps data about people.
#[async_trait::async_trait]
pub trait Keeper: Send + Sync {
    /// All of it, as lists by name.
    async fn copy(&self, app: &App, who: &Person) -> Result<Map<String, Value>>;

    /// Forgets it, and gives back how many of what. Asked twice, it finds nothing the second time.
    async fn forget(&self, app: &App, who: &Person) -> Result<Vec<(&'static str, u64)>>;
}

/// Everyone who keeps something.
#[derive(Default)]
pub struct Keepers(RwLock<Vec<Arc<dyn Keeper>>>);

impl Keepers {
    pub fn add(&self, keeper: impl Keeper + 'static) {
        self.0.write().unwrap_or_else(|e| e.into_inner()).push(Arc::new(keeper));
    }

    fn all(&self) -> Vec<Arc<dyn Keeper>> {
        self.0.read().unwrap_or_else(|e| e.into_inner()).clone()
    }

    /// What all of them have about someone.
    pub async fn copy(&self, app: &App, who: &Person) -> Result<Map<String, Value>> {
        let mut found = Map::new();
        for keeper in self.all() {
            found.extend(keeper.copy(app, who).await?);
        }
        Ok(found)
    }

    /// Has all of them forget someone, and gives back how much that was.
    pub async fn forget(&self, app: &App, who: &Person) -> Result<Map<String, Value>> {
        let mut counts = Map::new();
        for keeper in self.all() {
            counts.extend(
                keeper.forget(app, who).await?.into_iter().map(|(k, n)| (k.into(), json!(n))),
            );
        }
        counts.extend(forget_here(app, who).await?);
        Ok(counts)
    }
}

/// The engine's own: work that is over, events that were told, and the audit log. The log keeps
/// what was done to the account, without the address.
async fn forget_here(app: &App, who: &Person) -> Result<Vec<(String, Value)>> {
    let (id, email) = (&who.id, who.email.as_deref().unwrap_or(&who.id));
    let jobs = app
        .db
        .run(sql!(
            "DELETE FROM pb.jobs WHERE state IN ('done', 'failed', 'cancelled')
                AND (strpos(target, {email}) > 0 OR strpos(payload::text, {email}) > 0
                    OR strpos(payload::text, {id}) > 0)"
        ))
        .await?;
    let events = app
        .db
        .run(sql!(
            "DELETE FROM pb.events WHERE sent_at IS NOT NULL
                AND (strpos(data::text, {email}) > 0 OR strpos(data::text, {id}) > 0)"
        ))
        .await?;
    app.db
        .run(sql!(
            "UPDATE pb.audit SET details = details - 'email' WHERE target = {id} AND details ? 'email'"
        ))
        .await?;
    Ok(vec![("jobs".into(), json!(jobs)), ("events".into(), json!(events))])
}
