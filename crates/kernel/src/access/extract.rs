//! Lets handlers take a [`Ctx`], an [`Open`] or an [`Admin`] as an argument.
//!
//! [`identify`](super::identify) left the context on the request. Here it is only taken from there
//! and checked against what the handler asks for.

use std::convert::Infallible;

use axum::{extract::FromRequestParts, http::request::Parts};

use super::{Admin, Ctx, Open};
use crate::{Credential, Error, Result};

impl<S: Send + Sync> FromRequestParts<S> for Open {
    type Rejection = Infallible;

    async fn from_request_parts(parts: &mut Parts, _: &S) -> std::result::Result<Self, Infallible> {
        Ok(Self(
            parts.extensions.get::<Ctx>().cloned().unwrap_or_default(),
        ))
    }
}

impl<S: Send + Sync> FromRequestParts<S> for Ctx {
    type Rejection = Error;

    /// A 401 without a key.
    async fn from_request_parts(parts: &mut Parts, _: &S) -> Result<Self> {
        let ctx = parts.extensions.get::<Ctx>().cloned().unwrap_or_default();
        if ctx.credential == Credential::None {
            return Err(Error::unauthorized(
                "Send one of this project's API keys in the apikey header.",
            )
            .code("missing_api_key"));
        }
        Ok(ctx)
    }
}

impl<S: Send + Sync> FromRequestParts<S> for Admin {
    type Rejection = Error;

    /// A 401 without a key, and a 403 with one that is not secret.
    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Self> {
        let ctx = Ctx::from_request_parts(parts, state).await?;
        if !ctx.is_service() {
            return Err(Error::forbidden("This needs a secret key.").code("secret_key_needed"));
        }
        Ok(Self(ctx))
    }
}
