//! What Studio sends about a person.

use crate::engine::Result;
use serde::Deserialize;
use serde_json::Value;

use crate::auth::{config, service::Svc, users};

/// What a new person has, or what changes about one.
#[derive(Deserialize)]
pub struct UserChange {
    pub email: Option<String>,
    pub password: Option<String>,
    pub username: Option<String>,
    pub name: Option<String>,
    /// An empty one takes the number away.
    pub phone: Option<String>,
    pub avatar_url: Option<String>,
    pub roles: Option<Vec<String>>,
    pub app_metadata: Option<Value>,
    pub user_metadata: Option<Value>,
    pub blocked: Option<bool>,
    pub email_verified: Option<bool>,
}

impl UserChange {
    /// Checks both kinds of data.
    pub fn check(&self) -> Result<()> {
        for data in [&self.app_metadata, &self.user_metadata].into_iter().flatten() {
            users::metadata(data)?;
        }
        Ok(())
    }

    /// The password's hash, when there is a password and it is good enough.
    pub async fn hash(
        &self,
        svc: &Svc,
        settings: &config::Settings,
        email: &str,
        user: Option<&users::User>,
    ) -> Result<Option<String>> {
        let Some(password) = &self.password else {
            return Ok(None);
        };
        svc.new_hash(settings, password, email, user).await.map(Some)
    }
}
