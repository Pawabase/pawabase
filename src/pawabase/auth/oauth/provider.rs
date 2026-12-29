//! A provider: where it is asked, and with what.

use crate::engine::{Error, Result};
use ax1s_auth::SigningKey;
use ax1s_db::{Record, sql};
use serde_json::{Value, json};

use super::{discovery::Asked, options::Options};
use crate::auth::{service::Svc, sso::Connection};

/// A provider an admin set up, with its secret opened.
pub struct Provider {
    pub name: String,
    pub client_id: String,
    pub secret: String,
    pub scopes: Vec<String>,
    pub options: Options,
    /// Set when it is an organization's own sign-in.
    pub sso: Option<Connection>,
}

impl Provider {
    /// Reads one that is turned on.
    pub async fn load(svc: &Svc, name: &str) -> Result<Option<Self>> {
        let Some(row) = svc
            .app
            .db
            .maybe::<Record>(sql!(
                "SELECT client_id, sealed, scopes, options \
                    FROM auth.providers WHERE name = {name} \
                    AND enabled"
            ))
            .await?
        else {
            return Self::of_org(svc, name).await;
        };
        let secret = match row.get::<_, Option<Vec<u8>>>(1) {
            Some(sealed) => {
                String::from_utf8(svc.app.seal.open(&format!("provider {name}"), &sealed)?)
                    .map_err(Error::internal)?
            }
            None => String::new(),
        };
        Ok(Some(Self {
            name: name.into(),
            client_id: row.get(0),
            secret,
            scopes: row.get(2),
            options: serde_json::from_value(row.get(3)).map_err(Error::internal)?,
            sso: None,
        }))
    }

    /// An organization's own, which has the same way there and back.
    async fn of_org(svc: &Svc, name: &str) -> Result<Option<Self>> {
        let Some(sso) = Connection::find(&svc.app.db, name).await?.filter(|sso| sso.enabled) else {
            return Ok(None);
        };
        Ok(Some(Self {
            name: name.into(),
            client_id: sso.client_id.clone(),
            secret: sso.secret(svc)?,
            scopes: sso.scopes.split_whitespace().map(Into::into).collect(),
            options: Options { issuer: Some(sso.issuer.clone()), ..Default::default() },
            sso: Some(sso),
        }))
    }

    /// Whose Microsoft accounts may sign in.
    pub fn tenant(&self) -> &str {
        self.options.tenant.as_deref().unwrap_or("common")
    }
}

/// Where the provider sends people back to. An admin enters this address at the provider.
pub fn callback(svc: &Svc, provider: &str) -> String {
    format!("{}/auth/v1/callback/{provider}", svc.app.settings.public_url)
}

/// The directory all personal Microsoft accounts are in.
pub const MICROSOFT_PEOPLE: &str = "9188040d-6c67-4c5b-b112-36a304b66dad";

/// Where a provider is asked. `basic`: the secret goes in a header instead of the form.
pub struct Addresses {
    pub authorize: String,
    pub token: String,
    /// Its keys, when it gives an id_token.
    pub jwks: Option<String>,
    pub scopes: &'static str,
    pub basic: bool,
}

impl Provider {
    /// Its addresses: known ones, or what its discovery document says.
    pub async fn addresses(&self, svc: &Svc) -> Asked<Addresses> {
        let fixed =
            |authorize: &str, token: &str, jwks: Option<&str>, scopes: &'static str| Addresses {
                authorize: authorize.into(),
                token: token.into(),
                jwks: jwks.map(Into::into),
                scopes,
                basic: false,
            };
        Ok(match self.name.as_str() {
            "google" => fixed(
                "https://accounts.google.com/o/oauth2/v2/auth",
                "https://oauth2.googleapis.com/token",
                Some("https://www.googleapis.com/oauth2/v3/certs"),
                "openid email profile",
            ),
            "github" => fixed(
                "https://github.com/login/oauth/authorize",
                "https://github.com/login/oauth/access_token",
                None,
                "read:user user:email",
            ),
            "discord" => fixed(
                "https://discord.com/oauth2/authorize",
                "https://discord.com/api/oauth2/token",
                None,
                "identify email",
            ),
            "apple" => fixed(
                "https://appleid.apple.com/auth/authorize",
                "https://appleid.apple.com/auth/token",
                Some("https://appleid.apple.com/auth/keys"),
                "name email",
            ),
            "microsoft" => {
                let base = format!("https://login.microsoftonline.com/{}", self.tenant());
                fixed(
                    &format!("{base}/oauth2/v2.0/authorize"),
                    &format!("{base}/oauth2/v2.0/token"),
                    Some(&format!("{base}/discovery/v2.0/keys")),
                    "openid email profile",
                )
            }
            _ => {
                let found = svc
                    .discovery
                    .document(self.options.issuer.as_deref().ok_or("it has no issuer")?)
                    .await?;
                // the standard's own default is Basic
                let basic = found
                    .token_endpoint_auth_methods_supported
                    .as_ref()
                    .is_none_or(|all| !all.iter().any(|m| m == "client_secret_post"));
                Addresses {
                    authorize: found.authorization_endpoint,
                    token: found.token_endpoint,
                    jwks: Some(found.jwks_uri),
                    scopes: "openid email profile",
                    basic,
                }
            }
        })
    }

    /// Apple's secret is a short-lived token signed with the key it gave.
    pub fn client_secret(&self) -> Asked<String> {
        if self.name != "apple" {
            return Ok(self.secret.clone());
        }
        let now = chrono::Utc::now().timestamp();
        let key =
            SigningKey::from_pem(&self.secret).map_err(|_| "the private key cannot be read")?;
        let claims = json!({
            "iss": self.options.team_id,
            "iat": now,
            "exp": now + 300,
            "aud": "https://appleid.apple.com",
            "sub": self.client_id,
        });
        let name = self.options.key_id.as_deref().unwrap_or_default();
        let token = key.token(name, &claims).map_err(|_| "the private key cannot sign")?;
        Ok(token.into_string())
    }

    /// Whether an id_token's issuer is this provider. For Microsoft the issuer names the directory,
    /// which must be one of those let in.
    pub fn made_by(&self, issuer: &str, claims: &serde_json::Map<String, Value>) -> bool {
        match self.name.as_str() {
            "google" => matches!(issuer, "https://accounts.google.com" | "accounts.google.com"),
            "apple" => issuer == "https://appleid.apple.com",
            "microsoft" => {
                let directory = claims.get("tid").and_then(Value::as_str).unwrap_or_default();
                uuid::Uuid::parse_str(directory).is_ok()
                    && issuer == format!("https://login.microsoftonline.com/{directory}/v2.0")
                    && match self.tenant() {
                        "common" => true,
                        "organizations" => directory != MICROSOFT_PEOPLE,
                        "consumers" => directory == MICROSOFT_PEOPLE,
                        one => directory.eq_ignore_ascii_case(one),
                    }
            }
            _ => {
                self.options.issuer.as_deref().is_some_and(|wanted| {
                    wanted.trim_end_matches('/') == issuer.trim_end_matches('/')
                })
            }
        }
    }
}
