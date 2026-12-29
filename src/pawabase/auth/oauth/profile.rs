//! Who a provider says someone is.

use serde_json::{Value, json};

use super::{
    discovery::Asked,
    provider::{MICROSOFT_PEOPLE, Provider, callback},
};
use crate::auth::service::Svc;

/// What a provider says about someone. `confirmed`: it vouches for the address.
pub struct Profile {
    pub subject: String,
    pub email: Option<String>,
    pub confirmed: bool,
    pub name: String,
    pub picture: Option<String>,
    /// Everything it said, when it said it in an id_token.
    pub claims: Value,
}

impl Provider {
    /// Trades the code for who it is about.
    ///
    /// A provider with keys gives an id_token, which is checked. GitHub and Discord have none, so
    /// they are asked with the access token.
    pub async fn profile(&self, svc: &Svc, code: &str, state: &str) -> Asked<Profile> {
        let at = self.addresses(svc).await?;
        let (secret, verifier, callback) =
            (self.client_secret()?, svc.derive("pkce", state), callback(svc, &self.name));
        let mut form = vec![
            ("grant_type", "authorization_code"),
            ("code", code),
            ("redirect_uri", &callback),
            ("code_verifier", &verifier),
        ];
        if !at.basic {
            form.extend([("client_id", self.client_id.as_str()), ("client_secret", &secret)]);
        }
        let encode =
            |text: &str| url::form_urlencoded::byte_serialize(text.as_bytes()).collect::<String>();
        let given = svc
            .discovery
            .ask(
                |http, url| {
                    let request = http.post(url).form(&form);
                    if at.basic {
                        request.basic_auth(encode(&self.client_id), Some(encode(&secret)))
                    } else {
                        request
                    }
                },
                &at.token,
            )
            .await?;
        let text = |value: &Value, name: &str| {
            value.get(name).and_then(Value::as_str).filter(|t| !t.is_empty()).map(str::to_owned)
        };
        if let Some(jwks) = &at.jwks {
            let token = text(&given, "id_token").ok_or("it gave no id_token")?;
            let claims = svc
                .discovery
                .claims(
                    &token,
                    jwks,
                    &self.client_id,
                    &svc.derive("nonce", state),
                    |issuer, claims| self.made_by(issuer, claims),
                )
                .await?;
            let claims = Value::Object(claims);
            // Apple writes "true"; Microsoft lets a directory's admin write any address, and says
            // so only when asked
            let yes = |name: &str| {
                matches!(claims.get(name), Some(Value::Bool(true)))
                    || claims.get(name).and_then(Value::as_str) == Some("true")
            };
            let confirmed = match self.name.as_str() {
                "microsoft" => {
                    claims["tid"] == MICROSOFT_PEOPLE
                        || yes("xms_edov")
                        || claims["xms_edov"] == "1"
                }
                _ => yes("email_verified"),
            };
            return Ok(Profile {
                subject: text(&claims, "sub").ok_or("it did not say who this is")?,
                email: text(&claims, "email").or_else(|| {
                    // Entra leaves the address out of some directories' tokens, and calls people by it
                    let named = text(&claims, "preferred_username").filter(|n| n.contains('@'));
                    named.filter(|_| self.sso.is_some())
                }),
                confirmed,
                name: text(&claims, "name").unwrap_or_default(),
                picture: text(&claims, "picture"),
                claims: claims.clone(),
            });
        }
        let access = text(&given, "access_token").ok_or("it gave no access token")?;
        let (person, base) = if self.name == "github" {
            ("https://api.github.com/user", "")
        } else {
            ("https://discord.com/api/users/@me", "https://cdn.discordapp.com/avatars")
        };
        let person =
            svc.discovery.ask(|http, url| http.get(url).bearer_auth(&access), person).await?;
        let subject = match person.get("id") {
            Some(Value::String(id)) if !id.is_empty() => id.clone(),
            Some(Value::Number(id)) => id.to_string(),
            _ => return Err("it did not say who this is".into()),
        };
        if self.name == "discord" {
            let picture = text(&person, "avatar").map(|a| format!("{base}/{subject}/{a}.png"));
            return Ok(Profile {
                subject,
                email: text(&person, "email"),
                confirmed: person["verified"] == json!(true),
                name: text(&person, "global_name")
                    .or_else(|| text(&person, "username"))
                    .unwrap_or_default(),
                picture,
                claims: Value::Null,
            });
        }
        let emails = svc
            .discovery
            .ask(
                |http, url| http.get(url).bearer_auth(&access),
                "https://api.github.com/user/emails",
            )
            .await?;
        let main =
            emails.as_array().and_then(|all| all.iter().find(|e| e["primary"] == json!(true)));
        Ok(Profile {
            subject,
            email: main.and_then(|e| text(e, "email")),
            confirmed: main.is_some_and(|e| e["verified"] == json!(true)),
            name: text(&person, "name").or_else(|| text(&person, "login")).unwrap_or_default(),
            picture: text(&person, "avatar_url"),
            claims: Value::Null,
        })
    }
}
