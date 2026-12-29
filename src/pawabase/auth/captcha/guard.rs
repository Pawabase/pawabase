//! Around the addresses of signing in: asks for a check when one is needed, and learns from how
//! the request ended. The handlers know nothing of it.

use ax1s_http::{Body, HeaderValue, IntoResponse, Next, Request, RequestExt, Response};
use serde_json::Value;

use super::{
    ACTIONS,
    decide::{Asked, Passed, decide, note},
    risk::learn,
    settings::Mode,
};
use crate::auth::service::Svc;
use crate::engine::{Ctx, Error, Result};

const TOKEN: &str = "x-captcha-token";
const CLEARANCE: &str = "x-captcha-clearance";

/// The middleware.
pub async fn guard(request: Request, next: Next) -> Response {
    match guarded(request, next).await {
        Ok(answer) => answer,
        Err(error) => error.into_response(),
    }
}

async fn guarded(request: Request, next: Next) -> Result<Response> {
    let svc = request.shared::<Svc>().cloned().ok_or_else(|| Error::internal("no sign-in"))?;
    let settings = svc.settings().await?;
    let conf = &settings.captcha;
    let path = request.uri().path().trim_end_matches('/').to_owned();
    let action = ACTIONS.iter().find(|(_, of)| *of == path).map(|(name, _)| *name);
    let ctx = request.extensions().get::<Ctx>().cloned().unwrap_or_default();
    // without a key the handler refuses it
    let (Some(action), false) =
        (action, conf.mode == Mode::Off || ctx.credential == Default::default())
    else {
        return Ok(next.run(request).await);
    };

    let word = |name: &str| request.header(name).filter(|word| !word.is_empty()).map(str::to_owned);
    let (token, clearance) = (word(TOKEN), word(CLEARANCE));
    let grant = grant_in(request.uri().query());
    let (head, body) = request.into_parts();
    // the route's limit is on it already
    let body = body.bytes(usize::MAX).await.map_err(|_| {
        Error::new(
            ax1s_http::Status::PAYLOAD_TOO_LARGE,
            "payload_too_large",
            "That is more than this address takes.",
        )
    })?;
    let sent: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
    let request = Request::from_parts(head, Body::from(body));
    if action == "signin" {
        let grant = grant.as_deref().or(sent["grant_type"].as_str());
        if grant.is_some_and(|grant| grant != "password") {
            return Ok(next.run(request).await);
        }
    }

    let text = |name: &str| sent[name].as_str().map(str::trim).filter(|text| !text.is_empty());
    let asked = Asked {
        ctx: &ctx,
        action,
        account: text("email").or(text("username")).or(text("phone")),
        token: token.as_deref().or(text("captcha_token")),
    };
    let earned = match decide(&svc, conf, &asked, clearance.as_deref()).await? {
        Ok(Passed::Unguarded) => return Ok(next.run(request).await),
        Ok(Passed::Through(earned)) => earned,
        Err(refusal) => {
            note(&svc, &asked, &refusal).await?;
            return Err(refusal.into());
        }
    };
    let mut answer = next.run(request).await;
    learn(&svc.captcha.memory, conf, &ctx, action, asked.account, answer.status().as_u16());
    if let Some(earned) = earned.and_then(|earned| HeaderValue::from_str(&earned).ok()) {
        answer.headers_mut().insert(CLEARANCE, earned);
    }
    Ok(answer)
}

/// The grant, when it is in the address. Read as the handler reads it: escaped letters too.
fn grant_in(query: Option<&str>) -> Option<String> {
    reqwest::Url::parse(&format!("http://x/?{}", query?))
        .ok()?
        .query_pairs()
        .find(|(name, _)| name == "grant_type")
        .map(|(_, value)| value.into_owned())
}
