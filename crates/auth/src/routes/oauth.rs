//! Signing in with someone else's account: Google, GitHub, Microsoft, Discord, Apple, or anyone who
//! speaks OpenID Connect.

use axum::{
    Form, Json,
    extract::{Path, Query},
    http::{HeaderMap, StatusCode},
    response::Response,
};
use kernel::{Ctx, Error, Open, Result, crypto::same, events::Events};
use serde::Deserialize;
use serde_json::{Value, json};
use url::Url;

use crate::{
    codes::{self, spent},
    history::{self, Entry},
    oauth::{Back, Provider, Start, arrive, challenge_of, leave},
    pages::{page, refused},
    service::{Body, Svc},
    sessions::Proof,
    templates::escape,
    users::{self, User},
};

/// `GET /auth/v1/authorize/{provider}`: sends a browser to a provider.
///
/// With a `link_token` it shows a page first, that says whose account the provider will be added
/// to.
pub async fn start(
    svc: Svc,
    ctx: Open,
    Path(provider): Path<String>,
    Query(sent): Query<Start>,
) -> Response {
    // adding a provider to an account takes a press of a button that says whose account it is: a
    // link from someone else must not do it by itself
    let answer = match &sent.link_token {
        Some(token) => ask_link(&svc, &provider, token, sent.redirect_to.as_deref()).await,
        None => leave(&svc, &ctx, &provider, sent, None).await,
    };
    answer.unwrap_or_else(|e| refused(&e))
}

/// That page. The token is not used up by looking.
async fn ask_link(svc: &Svc, provider: &str, token: &str, to: Option<&str>) -> Result<Response> {
    let client = svc.app.db().await?;
    let code = codes::look(&client, codes::LINK, token).await?;
    let user = User::by_id(&client, &code.user_id.ok_or_else(spent)?)
        .await?
        .ok_or_else(spent)?;
    let to = to
        .map(|to| {
            format!(
                "<input type=hidden name=redirect_to value=\"{}\">",
                escape(to)
            )
        })
        .unwrap_or_default();
    Ok(page(
        StatusCode::OK,
        "Add a way to sign in",
        &format!(
            "Whoever uses your {provider} account can then sign in as {}.",
            user.email.as_deref().unwrap_or(&user.username)
        ),
        &format!(
            "<form method=post><input type=hidden name=link_token value=\"{}\">\
                {to}<button>Continue</button></form>",
            escape(token)
        ),
    ))
}

/// `POST /auth/v1/authorize/{provider}`: the page's button: adds a provider to an account. Only a
/// press on our own page counts, not a form on someone else's.
pub async fn start_link(
    svc: Svc,
    ctx: Open,
    headers: HeaderMap,
    Path(provider): Path<String>,
    Form(sent): Form<Start>,
) -> Response {
    let ours = Url::parse(&svc.app.settings.public_url)
        .map(|u| u.origin().ascii_serialization())
        .unwrap_or_default();
    let from = headers
        .get("origin")
        .and_then(|v| v.to_str().ok())
        .unwrap_or_default();
    let same_site =
        headers.get("sec-fetch-site").and_then(|v| v.to_str().ok()) == Some("same-origin");
    let run = async {
        if from != ours && !same_site {
            return Err(Error::forbidden("Open the link from the app again."));
        }
        let code = codes::take(
            &svc.app.db().await?,
            codes::LINK,
            sent.link_token.as_deref().ok_or_else(spent)?,
        )
        .await?;
        if code.data["provider"] != json!(provider) {
            return Err(spent());
        }
        leave(
            &svc,
            &ctx,
            &provider,
            sent,
            Some((
                code.user_id.ok_or_else(spent)?,
                code.data["session"].as_str().map(str::to_owned),
            )),
        )
        .await
    };
    run.await.unwrap_or_else(|e| refused(&e))
}

/// `GET /auth/v1/callback/{provider}`: where a provider sends the browser back to.
pub async fn back(
    svc: Svc,
    ctx: Open,
    headers: HeaderMap,
    Path(provider): Path<String>,
    Query(sent): Query<Back>,
) -> Response {
    arrive(&svc, &ctx, &headers, &provider, sent).await
}

/// `POST /auth/v1/callback/{provider}`: the same for Apple, which sends a form.
pub async fn back_form(
    svc: Svc,
    ctx: Open,
    headers: HeaderMap,
    Path(provider): Path<String>,
    Form(sent): Form<Back>,
) -> Response {
    arrive(&svc, &ctx, &headers, &provider, sent).await
}

/// The code, and PKCE's word when there was a challenge.
#[derive(Deserialize)]
pub struct Exchange {
    code: String,
    code_verifier: Option<String>,
}

/// `POST /auth/v1/token/exchange`: trades the code an app got for a session.
pub async fn exchange(svc: Svc, ctx: Ctx, Body(sent): Body<Exchange>) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let client = svc.app.db().await?;
    let code = codes::take(&client, codes::EXCHANGE, &sent.code).await?;
    let good = match (code.data["challenge"].as_str(), &sent.code_verifier) {
        (Some(challenge), Some(verifier)) => same(challenge, &challenge_of(verifier)),
        (None, None) => true,
        _ => false,
    };
    if !good {
        return Err(spent());
    }
    let user = User::by_id(&client, &code.user_id.ok_or_else(spent)?)
        .await?
        .ok_or_else(spent)?;
    drop(client);
    svc.sign_in_whole(
        &ctx,
        &user,
        Proof {
            method: code.data["method"].as_str().unwrap_or("oauth"),
            aal: "aal1",
            org: None,
        },
        "You are known.",
    )
    .await
    .map(Json)
}

/// Which provider, and where to go afterwards.
#[derive(Deserialize)]
pub struct Link {
    provider: String,
    redirect_to: Option<String>,
}

/// `POST /auth/v1/identities/link`: the address to open for adding a provider to one's account.
pub async fn link(svc: Svc, ctx: Ctx, Query(sent): Query<Link>) -> Result<Json<Value>> {
    let to = svc
        .settings()
        .await?
        .redirect(sent.redirect_to.as_deref())?;
    Provider::load(&svc, &sent.provider).await?.ok_or_else(|| {
        Error::not_found("This project has no such provider.").code("provider_not_found")
    })?;
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    svc.second_step(&ctx, &user)?;
    if user.anonymous {
        return Err(Error::conflict("A guest makes a full account first.").code("anonymous"));
    }
    let token = codes::issue(
        &client,
        codes::LINK,
        Some(&user.id),
        None,
        &json!({"provider": sent.provider, "session": ctx.user()?.session}),
    )
    .await?;
    let mut url = Url::parse(&format!(
        "{}/auth/v1/authorize/{}",
        svc.app.settings.public_url, sent.provider
    ))
    .map_err(Error::internal)?;
    url.query_pairs_mut().append_pair("link_token", &token);
    if let Some(to) = to {
        url.query_pairs_mut().append_pair("redirect_to", &to);
    }
    Ok(Json(json!({"url": url.as_str()})))
}

/// `DELETE /auth/v1/identities/{id}`: takes a provider away, unless it is the last way in.
pub async fn unlink(svc: Svc, ctx: Ctx, Path(id): Path<i64>) -> Result<StatusCode> {
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    svc.second_step(&ctx, &user)?;
    let tx = client.transaction().await?;
    tx.query_one(
        "SELECT 1 FROM auth.users WHERE id = $1 FOR UPDATE",
        &[&user.id],
    )
    .await?;
    let Some(row) = tx
        .query_opt(
            "DELETE FROM auth.identities WHERE id = $1 \
                AND user_id = $2 RETURNING provider",
            &[&id, &user.id],
        )
        .await?
    else {
        return Err(Error::not_found("There is no such identity."));
    };
    users::has_way_in(&tx, &user.id).await?;
    let provider: String = row.get(0);
    history::note(
        &tx,
        &ctx,
        true,
        Entry::of("identity_unlinked", &provider, &user),
    )
    .await?;
    Events::emit(
        &tx,
        "auth.identity.unlinked",
        &json!({"user_id": user.id, "provider": provider}),
        Some(&user.id),
        0,
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
