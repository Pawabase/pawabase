//! The person behind a request.

use deadpool_postgres::GenericClient;
use kernel::{Ctx, Error, Result};

use super::user::User;
use crate::service::Svc;

impl Svc {
    /// The person whose token this is, as they are now: the session must still be there.
    pub async fn me(&self, client: &impl GenericClient, ctx: &Ctx) -> Result<User> {
        let caller = ctx.user()?;
        let live = client
            .query_opt(
                &client
                    .prepare_cached(
                        "SELECT 1 FROM auth.sessions WHERE id = $1 \
                            AND user_id = $2 AND ended_at IS NULL \
                            AND expires_at > now()",
                    )
                    .await?,
                &[&caller.session, &caller.id],
            )
            .await?;
        let user = if live.is_some() {
            User::by_id(client, &caller.id).await?
        } else {
            None
        };
        let user = user
            .ok_or_else(|| Error::unauthorized("This session has ended.").code("session_ended"))?;
        user.open()?;
        Ok(user)
    }

    /// Changing how an account is signed in to takes its second step, when it has one.
    pub fn second_step(&self, ctx: &Ctx, user: &User) -> Result<()> {
        if user.mfa && ctx.user()?.aal != "aal2" {
            return Err(Error::forbidden("Confirm your second step first.").code("mfa_needed"));
        }
        Ok(())
    }
}
