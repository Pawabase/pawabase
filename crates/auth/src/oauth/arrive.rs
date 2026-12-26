//! A browser comes back from a provider.

use axum::{
    http::{
        HeaderMap,
        header::{COOKIE, SET_COOKIE},
    },
    response::Response,
};
use kernel::{Ctx, Error, crypto::same};
use serde::Deserialize;
use serde_json::json;
use url::Url;

use super::{
    finish::{Done, finish},
    trip::{Trip, cookie_name},
};
use crate::{
    codes,
    history::{self, Entry},
    pages::{hand_over, refused},
    service::Svc,
};

/// What the provider sends along. `user` is Apple's, and only the first time.
#[derive(Deserialize)]
pub struct Back {
    pub code: Option<String>,
    pub state: Option<String>,
    pub error: Option<String>,
    pub user: Option<String>,
}

/// Checks that this browser is the one that left, finishes the trip, and sends it on to the app.
///
/// Without a trip that is known there is no address to trust, so the error is shown on a page here.
/// After that, errors go to the app.
pub async fn arrive(
    svc: &Svc,
    ctx: &Ctx,
    headers: &HeaderMap,
    provider: &str,
    sent: Back,
) -> Response {
    let lost = || {
        Error::invalid(
            "This sign-in took too long or was started in another browser. Go back to the \
                app and try again.",
        )
        .code("invalid_state")
    };
    let begin = async {
        svc.slow(ctx, "trip", 30)?;
        let state = sent
            .state
            .clone()
            .filter(|s| s.len() == 43)
            .ok_or_else(lost)?;
        let name = cookie_name(&state);
        let cookie = headers
            .get_all(COOKIE)
            .iter()
            .filter_map(|v| v.to_str().ok())
            .flat_map(|v| v.split(';'))
            .filter_map(|c| c.trim().split_once('='))
            .find(|(k, _)| *k == name)
            .map(|(_, v)| v.to_owned());
        // the browser that left is the one that comes back
        if !cookie.is_some_and(|c| same(&c, &svc.derive("trip", &state))) {
            return Err(lost());
        }
        let found = codes::take(&svc.app.db().await?, codes::OAUTH, &state)
            .await
            .map_err(|_| lost())?;
        let trip: Trip = serde_json::from_value(found.data).map_err(Error::internal)?;
        if trip.provider != provider {
            return Err(lost());
        }
        Ok((state, trip, found.user_id))
    };
    let (state, trip, linking) = match begin.await {
        Ok(begun) => begun,
        Err(error) => return refused(&error),
    };
    // what is allowed may have changed on the way
    let to = match svc
        .settings()
        .await
        .and_then(|s| s.redirect(trip.to.as_deref()))
    {
        Ok(Some(to)) => to,
        Ok(None) => return refused(&lost()),
        Err(error) => return refused(&error),
    };
    let mut response = match finish(svc, ctx, provider, &state, &trip, linking, sent).await {
        Ok(Done::Linked) => hand_over(&to, &json!({"linked": provider})),
        Ok(Done::Code(code)) => {
            let mut url = Url::parse(&to).expect("checked");
            url.query_pairs_mut().append_pair("code", &code);
            hand_over(url.as_str(), &json!({}))
        }
        Ok(Done::In(answer)) => hand_over(&to, &answer),
        Err(error) => {
            if let Ok(client) = svc.app.db().await {
                let _ = history::note(
                    &client,
                    ctx,
                    false,
                    Entry {
                        kind: "sign_in",
                        method: &format!("oauth:{provider}"),
                        user: None,
                        email: None,
                        reason: Some(error.code),
                    },
                )
                .await;
            }
            let mut answer = json!({"error": error.code});
            if let Some(token) = error.details.as_ref().and_then(|d| d.get("mfa_token")) {
                answer["mfa_token"] = token.clone();
            }
            hand_over(&to, &answer)
        }
    };
    if let Ok(gone) = format!(
        "{}=; Path=/auth/v1/callback; Max-Age=0; HttpOnly",
        cookie_name(&state)
    )
    .parse()
    {
        response.headers_mut().append(SET_COOKIE, gone);
    }
    response
}
