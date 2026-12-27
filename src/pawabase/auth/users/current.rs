//! The person behind a request.

use crate::engine::{Ctx, Error, Result};
use ax1s_db::{Executor, Record, sql};

use super::user::User;
use crate::auth::service::Svc;

impl Svc {
    /// The person whose token this is, as they are now: the session must still be there.
    pub async fn me(&self, db: &dyn Executor, ctx: &Ctx) -> Result<User> {
        let caller = ctx.user()?;
        let live = db
            .maybe::<Record>(sql!(
                "SELECT 1 FROM auth.sessions WHERE id = {caller.session} \
                            AND user_id = {caller.id} AND ended_at IS NULL \
                            AND expires_at > now()"
            ))
            .await?;
        let user = if live.is_some() { User::by_id(db, &caller.id).await? } else { None };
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
