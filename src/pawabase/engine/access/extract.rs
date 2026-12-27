//! Lets handlers take a [`Ctx`], an [`Open`] or an [`Admin`] as an argument.
//!
//! [`identify`](super::identify) left the context on the request. Here it is only taken from there
//! and checked against what the handler asks for.

use ax1s_http::{FromParts, Parts, Result};

use super::{Admin, Ctx, Open};
use crate::engine::{Credential, Error};

impl FromParts for Open {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        Ok(Self(parts.extensions.get::<Ctx>().cloned().unwrap_or_default()))
    }
}

impl FromParts for Ctx {
    /// A 401 without a key.
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let ctx = parts.extensions.get::<Ctx>().cloned().unwrap_or_default();
        if ctx.credential == Credential::None {
            let message = "Send one of this project's API keys in the apikey header.";
            return Err(Error::unauthorized(message).code("missing_api_key").into_http());
        }
        Ok(ctx)
    }
}

impl FromParts for Admin {
    /// A 401 without a key, and a 403 with one that is not secret.
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let ctx = Ctx::from_parts(parts).await?;
        if !ctx.is_service() {
            let error = Error::forbidden("This needs a secret key.").code("secret_key_needed");
            return Err(error.into_http());
        }
        Ok(Self(ctx))
    }
}
