//! Who may call a function.

use crate::engine::{Credential, Ctx, Error, Result};

use crate::functions::state::Named;
use crate::functions::state::{Access, Function};

/// Refuses whoever the function's settings do not let in.
pub fn allow(ctx: &Ctx, function: &Function) -> Result<()> {
    if function.access == Access::Named(Named::Public) {
        return Ok(());
    }
    if ctx.credential == Credential::None {
        return Err(Error::unauthorized(
            "Send one of this project's API keys in the apikey header.",
        )
        .code("missing_api_key"));
    }
    if function.access == Access::Named(Named::Key) || ctx.is_service() {
        return Ok(());
    }
    let caller = ctx.user()?;
    match &function.access {
        Access::Roles(roles) if !roles.iter().any(|role| caller.roles.contains(role)) => {
            Err(Error::forbidden("You are not allowed to call this function.").code("wrong_role"))
        }
        _ => Ok(()),
    }
}
