//! The provider: showing, saving, testing and describing it. A password or key is never sent back.

use std::{sync::Arc, time::Instant};

use axum::{Json, extract::State, http::StatusCode};
use kernel::{Admin, App, Error, Result, app::audit};
use lettre::{AsyncTransport, message::Mailbox};
use serde_json::{Value, json};

use crate::{
    provider::{Block, MASK, Sendly, Source, Try, Way, server, why, word},
    state::SharedMail,
};

/// `GET /mail/v1/manage/mail/provider`: what is saved, with secrets masked.
pub async fn show(mail: SharedMail, _: Admin) -> Json<Value> {
    Json(json!({"provider": mail.provider.load().shown()}))
}

/// `PUT /mail/v1/manage/mail/provider`: replaces the saved provider, or removes it when the block
/// is empty.
///
/// A masked secret keeps the stored one, but only while the host and kind stay the same. Otherwise
/// someone who may change settings, but does not know the password, could point the host at a
/// server of their own and be sent it.
pub async fn save(
    State(app): State<Arc<App>>,
    mail: SharedMail,
    ctx: Admin,
    Json(block): Json<Block>,
) -> Result<Json<Value>> {
    for address in [&block.from, &block.reply_to]
        .into_iter()
        .flatten()
        .filter(|a| !a.trim().is_empty())
    {
        if address.parse::<Mailbox>().is_err() {
            return Err(Error::invalid(format!(
                "\"{address}\" is not an email address."
            )));
        }
    }
    let Value::Object(mut block) = serde_json::to_value(block).map_err(Error::internal)? else {
        return Err(Error::internal("a provider is an object"));
    };
    let old = mail.provider.load().saved.clone();
    // a stored password is only for the server it was given for
    let same = old.get("host") == block.get("host") && old.get("kind") == block.get("kind");
    for (name, value) in block.iter_mut() {
        if value == MASK {
            *value = if same {
                old.get(name).cloned().unwrap_or_default()
            } else {
                return Err(Error::invalid(
                    "Enter the password or key again: it was saved for another provider.",
                ));
            };
        }
    }
    for name in block
        .values()
        .filter_map(|v| v.as_str()?.strip_prefix("secret://"))
    {
        if app.secret(name).await?.is_none() {
            return Err(Error::invalid(format!("There is no secret called {name}.")));
        }
    }
    let client = app.db().await?;
    if block.is_empty() {
        client.execute("DELETE FROM mail.provider", &[]).await?;
    } else {
        client
            .execute(
                "INSERT INTO mail.provider (sealed) \
                    VALUES ($1) ON CONFLICT (one) DO UPDATE \
                    SET sealed = excluded.sealed, updated_at = now()",
                &[&app
                    .seal
                    .seal("mail provider", Value::Object(block).to_string().as_bytes())],
            )
            .await?;
    }
    audit(
        &client,
        &ctx,
        "mail.provider.updated",
        "provider",
        json!({}),
    )
    .await?;
    drop(client);
    mail.read_again(&app).await?;
    app.tell("mail").await?;
    Ok(Json(json!({"provider": mail.provider.load().shown()})))
}

/// `DELETE /mail/v1/manage/mail/provider`: back to the server's own settings.
pub async fn remove(
    State(app): State<Arc<App>>,
    mail: SharedMail,
    ctx: Admin,
) -> Result<StatusCode> {
    app.db()
        .await?
        .execute("DELETE FROM mail.provider", &[])
        .await?;
    audit(
        &app.db().await?,
        &ctx,
        "mail.provider.removed",
        "provider",
        json!({}),
    )
    .await?;
    mail.read_again(&app).await?;
    app.tell("mail").await?;
    Ok(StatusCode::NO_CONTENT)
}

/// `GET /mail/v1/manage/mail/config`: the settings in force and where each comes from. For a
/// password it only says whether there is one.
pub async fn config(State(app): State<Arc<App>>, mail: SharedMail, _: Admin) -> Json<Value> {
    let p = mail.provider.load();
    let saved = |name: &str| p.saved.get(name).cloned().unwrap_or(Value::Null);
    let source = match p.from {
        Source::Saved => "saved",
        Source::Settings => "deployment",
        Source::Nowhere => "default",
    };
    let server = app
        .settings
        .smtp_url
        .as_deref()
        .filter(|_| p.from == Source::Settings)
        .and_then(|u| reqwest::Url::parse(u).ok());
    let host = server
        .as_ref()
        .map_or_else(|| saved("host"), |u| json!(u.host_str()));
    let port = server
        .as_ref()
        .map_or_else(|| saved("port"), |u| json!(u.port()));
    let password = server
        .as_ref()
        .map_or_else(|| !saved("password").is_null(), |u| u.password().is_some());
    let row = |setting: &str, value: Value, variable: &str| {
        json!({
            "setting": setting,
            "value": value,
            "source": source,
            "variable": variable,
            "global_variable": variable,
        })
    };
    let sendly = match &p.way {
        Way::Sendly(s) => {
            json!({
                "mode": s.mode(),
                "from": p.sender,
                "reply_to": p.reply_to,
                "source": "saved",
                "webhook": p.webhook_secret.is_some(),
            })
        }
        _ => Value::Null,
    };
    Json(json!({
        "configured": !matches!(p.way, Way::None),
        "provider": match &p.way {
            Way::Smtp(_) => "own",
            Way::Sendly(_) => "sendly",
            Way::None => "none",
        },
        "transport": if sendly.is_null() { "smtp" } else { "sendly" },
        "sendly": sendly,
        "suppressed": !p.ready(),
        "settings": [
            row("host", host, "SMTP_URL"),
            row("port", port, "SMTP_URL"),
            row("password", password.into(), "SMTP_URL"),
            row("from", p.sender.clone().into(), "MAIL_FROM"),
            row("reply_to", json!(p.reply_to), ""),
            row("suppress", p.paused.into(), ""),
        ],
        "source": match p.from {
            Source::Saved => "saved",
            Source::Settings => "variables",
            Source::Nowhere => "none",
        },
        "environment_prefix": "",
    }))
}

/// `POST /mail/v1/manage/mail/connection`: signs in to a mail server, or asks Sendly about a key,
/// without sending anything.
///
/// A saved password goes only to the server it was saved for, for the same reason as in [`save`].
pub async fn connection(
    State(app): State<Arc<App>>,
    mail: SharedMail,
    _: Admin,
    Json(trial): Json<Try>,
) -> Result<Json<Value>> {
    let saved = mail.provider.load().saved.clone();
    let real = async |value: Option<String>,
                      name: Option<String>,
                      kept: &str,
                      may: bool|
           -> Result<Option<String>> {
        let given = value
            .filter(|v| !v.is_empty() && v != MASK)
            .or(name.map(|n| format!("secret://{n}")))
            .or_else(|| word(&saved, kept).filter(|_| may).map(str::to_owned));
        match given {
            Some(v) => match v.strip_prefix("secret://") {
                Some(name) => app.secret(name).await,
                None => Ok(Some(v)),
            },
            None => Ok(None),
        }
    };
    if trial.provider == "sendly" {
        let key = real(trial.api_key, trial.api_key_secret, "api_key", true)
            .await?
            .unwrap_or_default();
        return Ok(Json(
            Sendly {
                http: app.http.clone(),
                key,
            }
            .check()
            .await,
        ));
    }
    let host = trial.host.trim().to_owned();
    if host.is_empty() {
        return Err(Error::invalid("Say the mail server's host."));
    }
    // a saved password goes to the server it was saved for and nowhere else
    let same = word(&saved, "host") == Some(&host);
    let (name, password) = (
        real(trial.username, None, "username", same).await?,
        real(trial.password, trial.password_secret, "password", same).await?,
    );
    let port = trial.port.unwrap_or(587);
    let mut steps = vec![format!("connected to {host}:{port}")];
    steps.push(match (&name, &password) {
        (Some(n), Some(p)) if n != p => format!("signed in as {n}"),
        (Some(_), Some(_)) => "signed in".into(),
        (Some(_), None) => "no password saved: sign-in not checked".into(),
        _ => "no sign-in needed".into(),
    });
    let began = Instant::now();
    let login = name.zip(password);
    Ok(Json(
        match server(&host, port, trial.use_ssl, trial.use_tls, login) {
            Err(error) => json!({"ok": false, "error": error}),
            Ok(server) => match server.test_connection().await {
                Ok(true) => {
                    steps.push(format!("took {} ms", began.elapsed().as_millis()));
                    json!({"ok": true, "steps": steps})
                }
                Ok(false) => {
                    json!({
                        "ok": false,
                        "error": "The server answered, but not as a mail server does.",
                    })
                }
                Err(error) => json!({"ok": false, "error": why(&error)}),
            },
        },
    ))
}
