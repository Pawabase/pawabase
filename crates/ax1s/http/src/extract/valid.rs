//! JSON that is checked before your code runs.

use super::FromRequest;
use crate::{Json, Request, Result};
use ax1s_validate::Validate;
use serde::de::DeserializeOwned;

/// Reads JSON and checks it with `ax1s-validate`. Everything that is wrong is answered at once.
#[derive(Debug, Clone, Copy, Default)]
pub struct Valid<T>(pub T);

impl<T: DeserializeOwned + Validate> FromRequest for Valid<T> {
    async fn from_request(req: Request) -> Result<Self> {
        let Json(value) = Json::<T>::from_request(req).await?;
        value.validate()?;
        Ok(Valid(value))
    }
}
