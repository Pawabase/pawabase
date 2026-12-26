//! The pages our emails open. A mail scanner opens links too, so opening one changes nothing: the
//! button does.

use axum::{
    Form,
    extract::{Path, Query},
    http::StatusCode,
    response::Response,
};
use kernel::{Error, Open, Result};
use serde::Deserialize;

use crate::{
    codes, email,
    pages::{hand_over, page, refused},
    service::Svc,
    templates::escape,
};

/// What is in the link.
#[derive(Deserialize)]
pub struct Link {
    #[serde(default)]
    token: String,
    redirect_to: Option<String>,
}

/// What the page's form sends.
#[derive(Deserialize)]
pub struct Pressed {
    #[serde(default)]
    token: String,
    redirect_to: Option<String>,
    password: Option<String>,
}

/// `GET /auth/v1/links/{kind}`: a page with a button that says what it will do.
pub async fn open(
    svc: Svc,
    _: Open,
    Path(kind): Path<String>,
    Query(link): Query<Link>,
) -> Response {
    let project = match svc.settings().await {
        Ok(settings) => settings.project_name.clone(),
        Err(error) => return refused(&error),
    };
    let (title, words, button) = match kind.as_str() {
        "verify" => (
            "Confirm your email address",
            format!("This finishes your account at {project}."),
            "Confirm",
        ),
        "magic" => ("Sign in", format!("Continue to {project}."), "Sign in"),
        "email_change" => (
            "Confirm your new email address",
            format!("You will use it for {project} from now on."),
            "Confirm",
        ),
        "recovery" => {
            let works = match svc.app.db().await {
                Ok(client) => email::can_recover(&client, &link.token).await,
                Err(error) => return refused(&error),
            };
            if !works {
                return refused(&codes::spent());
            }
            (
                "Choose a new password",
                format!("For your account at {project}."),
                "Save",
            )
        }
        "invite" => {
            return page(
                StatusCode::OK,
                "You are invited",
                &format!(
                    "Sign in to {project} with the address this was sent to, \
                        and accept the invitation there."
                ),
                "",
            );
        }
        _ => {
            return page(
                StatusCode::NOT_FOUND,
                "Nothing here",
                "This link leads nowhere.",
                "",
            );
        }
    };
    let password = if kind == "recovery" {
        "<label for=p>New password</label><input id=p name=password type=password \
            autocomplete=new-password required autofocus>"
    } else {
        ""
    };
    let redirect = link
        .redirect_to
        .map(|to| {
            format!(
                "<input type=hidden name=redirect_to value=\"{}\">",
                escape(&to)
            )
        })
        .unwrap_or_default();
    page(
        StatusCode::OK,
        title,
        &words,
        &format!(
            "<form method=post action=\"/auth/v1/links/{kind}\"><input type=hidden \
                name=token value=\"{}\">{redirect}{password}<button>{button}</button></form>",
            escape(&link.token)
        ),
    )
}

/// `POST /auth/v1/links/{kind}`: does it, and goes back to the app.
pub async fn press(
    svc: Svc,
    ctx: Open,
    Path(kind): Path<String>,
    Form(sent): Form<Pressed>,
) -> Response {
    match pressed(&svc, &ctx, &kind, sent).await {
        Ok(response) => response,
        Err(error) => refused(&error),
    }
}

/// What the button does.
async fn pressed(svc: &Svc, ctx: &Open, kind: &str, sent: Pressed) -> Result<Response> {
    svc.slow(ctx, "code", 30)?;
    let to = svc
        .settings()
        .await?
        .redirect(sent.redirect_to.as_deref())?;
    let answer = match kind {
        "verify" => email::verified(svc, ctx, &sent.token).await?,
        "magic" => email::by_link(svc, ctx, &sent.token).await?,
        "recovery" => {
            email::new_password(
                svc,
                ctx,
                &sent.token,
                sent.password.as_deref().unwrap_or_default(),
            )
            .await?
        }
        "email_change" => email::changed(svc, ctx, &sent.token).await?,
        _ => return Err(Error::not_found("This link leads nowhere.")),
    };
    Ok(match to {
        Some(to) => hand_over(&to, &answer),
        None => page(
            StatusCode::OK,
            "All done",
            "You can close this page and go back to the app.",
            "",
        ),
    })
}
