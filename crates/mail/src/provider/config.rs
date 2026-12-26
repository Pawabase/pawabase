//! Where the project's mail goes.
//!
//! In order: a provider saved in Studio, the server's own `SMTP_URL`, or nowhere. With nowhere to
//! go a message is still written down, marked as held back, so a new project can be tried without a
//! mail account.
//!
//! The saved block is sealed in the database. A value may be `secret://NAME`, which stands for one
//! of the project's secrets and is looked up each time the provider is loaded.

use std::time::Duration;

use kernel::{App, Error, Result};
use serde_json::{Map, Value};

use super::{
    sendly::Sendly,
    smtp::{Server, server},
};

/// Which of the places above is in use.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Source {
    Saved,
    Settings,
    Nowhere,
}

/// How a message leaves. The connection pool or key it needs lives inside.
pub enum Way {
    Smtp(Server),
    Sendly(Sendly),
    None,
}

/// The provider in use, ready to send with.
pub struct Provider {
    pub way: Way,
    pub from: Source,
    pub sender: String,
    pub reply_to: Option<String>,
    pub paused: bool,
    /// As it was saved, references and all.
    pub saved: Map<String, Value>,
    pub webhook_secret: Option<String>,
}

impl Provider {
    /// Reads the saved provider, resolves its references to secrets, and falls back to the server's
    /// settings. A saved provider that cannot be used is logged and holds mail back instead of
    /// stopping the server.
    pub async fn load(app: &App) -> Result<Self> {
        let saved: Map<String, Value> = match app
            .db()
            .await?
            .query_opt("SELECT sealed FROM mail.provider", &[])
            .await?
        {
            Some(row) => serde_json::from_slice(
                &app.seal
                    .open("mail provider", row.get(0))
                    .map_err(Error::internal)?,
            )
            .map_err(Error::internal)?,
            None => Map::new(),
        };
        let mut block = saved.clone();
        for value in block.values_mut() {
            if let Some(name) = value.as_str().and_then(|v| v.strip_prefix("secret://")) {
                *value = app.secret(name).await?.map_or(Value::Null, Value::String);
            }
        }
        let sendly = word(&block, "kind") == Some("sendly");
        let (way, from) = if let Some(key) = word(&block, "api_key").filter(|_| sendly) {
            (
                Way::Sendly(Sendly {
                    http: app.http.clone(),
                    key: key.into(),
                }),
                Source::Saved,
            )
        } else if let Some(host) = word(&block, "host").filter(|_| !sendly) {
            let port = block
                .get("port")
                .and_then(Value::as_u64)
                .and_then(|p| u16::try_from(p).ok())
                .unwrap_or(587);
            let login = word(&block, "username")
                .zip(word(&block, "password"))
                .map(|(a, b)| (a.to_owned(), b.to_owned()));
            match server(
                host,
                port,
                block.get("use_ssl").and_then(Value::as_bool),
                block.get("use_tls").and_then(Value::as_bool),
                login,
            ) {
                Ok(server) => (Way::Smtp(server), Source::Saved),
                Err(error) => {
                    tracing::error!(error, "the saved mail provider cannot be used");
                    (Way::None, Source::Saved)
                }
            }
        } else if let Some(url) = &app.settings.smtp_url {
            // the address may hold a password, so what is wrong with it is not repeated
            (
                Way::Smtp(
                    Server::from_url(url)
                        .map_err(|_| {
                            Error::internal(
                                "SMTP_URL is not an address like smtps://user:password@host",
                            )
                        })?
                        .timeout(Some(Duration::from_secs(20)))
                        .build(),
                ),
                Source::Settings,
            )
        } else {
            (Way::None, Source::Nowhere)
        };
        let sender = word(&block, "from")
            .map(str::to_owned)
            .or_else(|| app.settings.mail_from.clone())
            .unwrap_or_default();
        if from == Source::Settings && sender.is_empty() {
            return Err(Error::internal("MAIL_FROM is needed with SMTP_URL"));
        }
        Ok(Self {
            way,
            from,
            sender,
            reply_to: word(&block, "reply_to").map(str::to_owned),
            paused: block.get("suppress") == Some(&Value::Bool(true)),
            webhook_secret: word(&block, "webhook_secret").map(str::to_owned),
            saved,
        })
    }

    /// Whether mail would really leave: there is a provider, and it is not paused.
    pub fn ready(&self) -> bool {
        !self.paused && !matches!(self.way, Way::None)
    }
}

/// A text setting, or nothing when it is missing or empty.
pub fn word<'a>(block: &'a Map<String, Value>, name: &str) -> Option<&'a str> {
    block
        .get(name)
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|v| !v.is_empty())
}
