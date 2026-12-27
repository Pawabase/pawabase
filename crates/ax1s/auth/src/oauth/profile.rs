//! Who came.

use super::{provider::Read, web::Web};
use crate::Claims;
use ax1s_core::{OrError, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;

/// Who came, as the other service says it.
///
/// Find them by `provider` and `id`, which never change. An e-mail address only says that this is
/// a user you know when `email_checked` is true.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Profile {
    /// The name of the service.
    pub provider: String,
    /// Who they are there.
    pub id: String,
    /// Their address.
    pub email: Option<String>,
    /// The service says that this address is theirs.
    pub email_checked: bool,
    /// Their name.
    pub name: Option<String>,
    /// What they are called there.
    pub handle: Option<String>,
    /// The address of a picture.
    pub picture: Option<String>,
    /// Everything it said.
    pub all: Value,
}

fn text(all: &Value, path: &str) -> Option<String> {
    match all.pointer(path)? {
        Value::String(text) if !text.is_empty() => Some(text.clone()),
        Value::Number(number) => Some(number.to_string()),
        _ => None,
    }
}

/// Some say it as a text.
fn yes(all: &Value, path: &str) -> bool {
    matches!(all.pointer(path), Some(Value::Bool(true)))
        || all.pointer(path).and_then(Value::as_str) == Some("true")
}

impl Profile {
    /// From the signed answer of OpenID Connect.
    pub(super) fn open(claims: &Claims) -> Result<Self> {
        let all = serde_json::to_value(claims)?;
        Self::usual(all)
    }

    fn usual(all: Value) -> Result<Self> {
        Ok(Self {
            provider: String::new(),
            id: text(&all, "/sub")
                .or_else(|| text(&all, "/id"))
                .or_unavailable("The other service did not say who came.")?,
            email: text(&all, "/email"),
            email_checked: yes(&all, "/email_verified"),
            name: text(&all, "/name"),
            handle: text(&all, "/preferred_username").or_else(|| text(&all, "/nickname")),
            picture: text(&all, "/picture"),
            all,
        })
    }

    /// Asks the service who a token belongs to.
    pub(super) async fn ask(web: &Web, about: &str, token: &str, read: Read) -> Result<Self> {
        let get = |url: &str| Web::json::<Value>(web.0.get(url).bearer_auth(token));
        let all = get(about).await?;
        let mut one = match read {
            // It puts everything in a box.
            Read::X => Self::usual(all.get("data").cloned().unwrap_or(all))?,
            _ => Self::usual(all)?,
        };
        let get_text = |path: &str| text(&one.all, path);
        match read {
            Read::Usual => {}
            Read::GitHub => {
                (one.handle, one.picture) = (get_text("/login"), get_text("/avatar_url"));
                // The address in the profile is any that they like. This is the checked one.
                let list = get(&format!("{about}/emails")).await?;
                let list: Vec<GitHubEmail> = serde_json::from_value(list).unwrap_or_default();
                let main = list.into_iter().find(|one| one.primary);
                one.email_checked = main.as_ref().is_some_and(|main| main.verified);
                one.email = main.map(|main| main.email).or(one.email);
            }
            Read::Discord => {
                one.email_checked = yes(&one.all, "/verified");
                one.name = get_text("/global_name");
                one.handle = get_text("/username");
                one.picture = get_text("/avatar").map(|hash| {
                    format!("https://cdn.discordapp.com/avatars/{}/{hash}.png", one.id)
                });
            }
            Read::Facebook => one.picture = get_text("/picture/data/url"),
            Read::X => {
                (one.handle, one.picture) = (get_text("/username"), get_text("/profile_image_url"));
            }
            Read::Spotify => {
                (one.name, one.picture) = (get_text("/display_name"), get_text("/images/0/url"));
            }
        }
        Ok(one)
    }
}

#[derive(Deserialize)]
struct GitHubEmail {
    email: String,
    primary: bool,
    verified: bool,
}
