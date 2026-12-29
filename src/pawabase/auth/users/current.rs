//! The person behind a request.

use crate::engine::{Ctx, Error, Result};
use ax1s_db::{Executor, Record, sql};

use super::user::User;
use crate::auth::{
    keys::{KEY_SESSION, MACHINE_SESSION},
    service::Svc,
};

impl Svc {
    /// The person whose token this is, as they are now: the session must still be there.
    pub async fn me(&self, db: &dyn Executor, ctx: &Ctx) -> Result<User> {
        self.in_session(ctx)?;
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

    /// Refuses a key of someone's own and a machine's. Either can be lost without anyone noticing,
    /// so neither changes an account.
    pub fn in_session(&self, ctx: &Ctx) -> Result<()> {
        let session = &ctx.user()?.session;
        if session.starts_with(KEY_SESSION) || session.starts_with(MACHINE_SESSION) {
            return Err(Error::forbidden("An API key cannot do this. Sign in instead.")
                .code("session_needed"));
        }
        Ok(())
    }

    /// Changing how an account is signed in to takes its second step, when it has one.
    pub fn second_step(&self, ctx: &Ctx, user: &User) -> Result<()> {
        if user.mfa && ctx.user()?.aal != "aal2" {
            return Err(Error::forbidden("Confirm your second step first.").code("mfa_needed"));
        }
        Ok(())
    }
}
