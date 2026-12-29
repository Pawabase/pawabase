//! Reading and changing the settings. They are one JSON value in `auth.settings`, kept in memory
//! for a few seconds.

use ax1s_db::{Executor, Record, sql};
use std::{
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};

use crate::engine::{Error, Result};
use serde_json::{Value, json};

use super::settings::Settings;
use crate::auth::{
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
        let row = self.app.db.maybe::<Record>(sql!("SELECT value FROM auth.settings")).await?;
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
        let db = &self.app.db;
        let tx = db.begin().await?;
        tx.run(sql!("INSERT INTO auth.settings (value) VALUES ({json!(Settings::default())}) ON CONFLICT (one) DO NOTHING"))
        .await?;
        let mut value: Value = tx.value(sql!("SELECT value FROM auth.settings FOR UPDATE")).await?;
        merge(&mut value, change);
        let settings: Settings = serde_json::from_value(value)
            .map_err(|e| unprocessable(format!("These settings cannot be used: {e}.")))?;
        settings.check()?;
        // whoever's password ran out chooses a new one through a mail
        if settings.password_policy.max_age_days > 0 && !self.app.can_mail() {
            return Err(unprocessable(
                "Passwords can only run out once the project can send mail: a new one is chosen \
                    through a mail.",
            ));
        }
        users::roles_exist(&tx, &settings.default_roles).await?;
        tx.run(sql!("UPDATE auth.settings SET value = {json!(settings)}, updated_at = now()"))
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
pub async fn providers(db: &dyn Executor) -> Result<Vec<String>> {
    Ok(db.values(sql!("SELECT name FROM auth.providers WHERE enabled ORDER BY name")).await?)
}
