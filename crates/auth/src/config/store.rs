//! Reading and changing the settings. They are one JSON value in `auth.settings`, kept in memory
//! for a few seconds.

use std::{
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};

use deadpool_postgres::GenericClient;
use kernel::{Error, Result};
use serde_json::{Value, json};

use super::settings::Settings;
use crate::{
    service::{Svc, unprocessable},
    users,
};

/// Another server's change is seen after this long.
const KEPT: Duration = Duration::from_secs(5);

/// The settings as they were last read, and when.
#[derive(Default)]
pub struct Config(Mutex<Option<(Instant, Arc<Settings>)>>);

impl Svc {
    /// The settings in force: what an admin saved, or the usual ones.
    pub async fn settings(&self) -> Result<Arc<Settings>> {
        if let Some((read, held)) = &*self.config.0.lock().unwrap_or_else(|e| e.into_inner())
            && read.elapsed() < KEPT
        {
            return Ok(held.clone());
        }
        let row = self
            .app
            .db()
            .await?
            .query_opt("SELECT value FROM auth.settings", &[])
            .await?;
        let settings = Arc::new(match row {
            Some(row) => serde_json::from_value(row.get(0)).map_err(Error::internal)?,
            None => Settings::default(),
        });
        *self.config.0.lock().unwrap_or_else(|e| e.into_inner()) =
            Some((Instant::now(), settings.clone()));
        Ok(settings)
    }

    /// Lays `change` over what is there. A null puts a field back to how it was at first.
    ///
    /// The row is locked meanwhile, so two admins who change different fields at once both get
    /// their way.
    pub async fn change_settings(&self, change: &Value) -> Result<Arc<Settings>> {
        if !change.is_object() {
            return Err(unprocessable("Send the settings to change as an object."));
        }
        let mut client = self.app.db().await?;
        let tx = client.transaction().await?;
        tx.execute(
            "INSERT INTO auth.settings (value) VALUES ($1) ON CONFLICT (one) DO NOTHING",
            &[&json!(Settings::default())],
        )
        .await?;
        let mut value: Value = tx
            .query_one("SELECT value FROM auth.settings FOR UPDATE", &[])
            .await?
            .get(0);
        merge(&mut value, change);
        let settings: Settings = serde_json::from_value(value)
            .map_err(|e| unprocessable(format!("These settings cannot be used: {e}.")))?;
        settings.check()?;
        users::roles_exist(&tx, &settings.default_roles).await?;
        tx.execute(
            "UPDATE auth.settings SET value = $1, updated_at = now()",
            &[&json!(settings)],
        )
        .await?;
        tx.commit().await?;
        let settings = Arc::new(settings);
        *self.config.0.lock().unwrap_or_else(|e| e.into_inner()) =
            Some((Instant::now(), settings.clone()));
        Ok(settings)
    }
}

/// Lays one JSON object over another, at every depth. A null removes the key.
fn merge(into: &mut Value, change: &Value) {
    match (into, change) {
        (Value::Object(into), Value::Object(change)) => {
            for (key, value) in change {
                if value.is_null() {
                    into.remove(key);
                } else {
                    merge(into.entry(key).or_insert(Value::Null), value);
                }
            }
        }
        (into, change) => *into = change.clone(),
    }
}

/// The names of the providers people can sign in with now.
pub async fn providers(client: &impl GenericClient) -> Result<Vec<String>> {
    Ok(client
        .query(
            "SELECT name FROM auth.providers WHERE enabled ORDER BY name",
            &[],
        )
        .await?
        .iter()
        .map(|r| r.get(0))
        .collect())
}
