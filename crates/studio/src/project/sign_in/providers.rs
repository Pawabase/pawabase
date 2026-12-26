//! Other services people can sign in with.

use kernel::{Error, Result};
use serde_json::Value;

use crate::client::Studio;
use crate::project::secrets::value;
use crate::project::sign_in::HELD;
use crate::request::encode;

/// Changes the providers that are different now, and removes those that are left out.
pub async fn change_providers(studio: &Studio, before: &Value, after: &Value) -> Result<()> {
    let Some(providers) = after["providers"].as_object() else {
        return Ok(());
    };
    let was = before["providers"].as_object().cloned().unwrap_or_default();
    for (name, provider) in providers
        .iter()
        .filter(|(name, provider)| was.get(*name) != Some(*provider))
    {
        let provider = prepare(studio, provider.clone()).await?;
        studio
            .ask(
                "PUT",
                &format!("/auth/v1/manage/providers/{}", encode(name)),
                Some(provider),
            )
            .await?;
    }
    for name in was.keys().filter(|name| !providers.contains_key(*name)) {
        studio
            .ask(
                "DELETE",
                &format!("/auth/v1/manage/providers/{}", encode(name)),
                None,
            )
            .await?;
    }
    Ok(())
}

/// A provider as the sign-in part takes it.
///
/// A secret that was not touched is left out, so the one that is kept stays; `secret://NAME` is one of the project's secrets. Addresses the server finds by
/// itself are left out too, and refused when there is no issuer to find them from.
async fn prepare(studio: &Studio, mut provider: Value) -> Result<Value> {
    for name in ["client_secret", "private_key"] {
        match provider[name].as_str() {
            Some("") | Some(HELD) => {
                provider.as_object_mut().map(|fields| fields.remove(name));
            }
            Some(given) => {
                if let Some(from) = given.strip_prefix("secret://") {
                    provider[name] = value(studio, from).await?.into();
                }
            }
            None => {}
        }
    }
    if let Some(key) = provider
        .as_object_mut()
        .and_then(|fields| fields.remove("private_key"))
    {
        provider["client_secret"] = key;
    }
    let endpoints = ["authorize_endpoint", "token_endpoint", "userinfo_endpoint"];
    let given = endpoints.iter().any(|name| {
        provider[*name]
            .as_str()
            .is_some_and(|address| !address.is_empty())
    });
    if given && provider["issuer"].as_str().is_none_or(str::is_empty) {
        return Err(Error::invalid(
            "This server finds a provider's addresses by itself. Give \
             its issuer, the address its sign-in belongs to.",
        ));
    }
    if let Some(fields) = provider.as_object_mut() {
        for own in [
            "authorize_endpoint",
            "token_endpoint",
            "userinfo_endpoint",
            "callback_url",
        ] {
            fields.remove(own);
        }
    }
    Ok(provider)
}
