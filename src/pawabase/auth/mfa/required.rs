//! Who has to have a second step.

use ax1s_db::sql;
use chrono::{TimeDelta, Utc};

use crate::auth::{config::Settings, service::Svc, users::User};
use crate::engine::Result;

/// The roles that make someone an administrator.
const ADMINS: [&str; 2] = ["admin", "owner"];

impl Svc {
    /// Whether someone without a second step has to set one up now.
    pub async fn needs_second_step(&self, settings: &Settings, user: &User) -> Result<bool> {
        let mfa = &settings.mfa;
        if !mfa.enabled || !(mfa.required || mfa.required_admins) {
            return Ok(false);
        }
        if user.created_at + TimeDelta::days(mfa.grace_days) > Utc::now() {
            return Ok(false);
        }
        if mfa.required || user.roles.iter().any(|r| ADMINS.contains(&r.as_str())) {
            return Ok(true);
        }
        let roles: Vec<String> = ADMINS.map(str::to_owned).into();
        Ok(self
            .app
            .db
            .value(sql!(
                "SELECT EXISTS (SELECT 1 FROM auth.org_members \
                    WHERE user_id = {user.id} AND role = ANY({roles}))"
            ))
            .await?)
    }
}
