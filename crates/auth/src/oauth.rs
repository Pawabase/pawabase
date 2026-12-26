//! Signing in with someone else's account: Google, GitHub, Microsoft, Discord, Apple, or anyone who speaks OpenID Connect.
//!
//! What a trip to a provider needs on the way back (PKCE's verifier, the nonce, the browser's cookie) is worked out from its `state`, which only the
//! browser and the provider see; the database holds the state's hash, and the trip works once.

use std::sync::Arc;
use axum::{Form, Json, Router, extract::{Path, Query}, http::{HeaderMap, StatusCode, header::{COOKIE, SET_COOKIE}}, response::{IntoResponse, Redirect, Response}, routing::{delete, get, post}};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use deadpool_postgres::GenericClient;
use kernel::{App, Ctx, Error, Open, Result, crypto::{same, sha256}, events::Events};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use url::Url;
use crate::{codes::{self, spent}, hooks, history::{self, Entry}, links::{hand_over, page}, mail::must_confirm, oidc::Asked, service::{Body, Svc, unprocessable}, sessions::Proof, templates::escape, users::{self, New, User}};

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/auth/v1/authorize/{provider}", get(start).post(start_link)).route("/auth/v1/callback/{provider}", get(back).post(back_form))
        .route("/auth/v1/token/exchange", post(exchange)).route("/auth/v1/identities/link", post(link)).route("/auth/v1/identities/{id}", delete(unlink))
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Options {
    /// OpenID Connect: whose accounts these are.
    pub issuer: Option<String>,
    /// Microsoft: common, organizations, consumers, or one directory's id.
    pub tenant: Option<String>,
    /// Apple.
    pub team_id: Option<String>, pub key_id: Option<String>,
    /// Believe this provider's addresses although it does not say they are confirmed. Only for a directory of your own.
    pub trust_email: bool,
}
pub struct Provider { pub name: String, pub client_id: String, pub secret: String, pub scopes: Vec<String>, pub options: Options }
pub const KNOWN: [&str; 5] = ["google", "github", "microsoft", "discord", "apple"];
const MICROSOFT_PEOPLE: &str = "9188040d-6c67-4c5b-b112-36a304b66dad";

/// What a provider says about someone.
struct Profile { subject: String, email: Option<String>, confirmed: bool, name: String, picture: Option<String> }
struct Addresses { authorize: String, token: String, /// Its keys, when it gives an id_token.
    jwks: Option<String>, scopes: &'static str, basic: bool }

impl Provider {
    async fn load(svc: &Svc, name: &str) -> Result<Option<Self>> {
        let Some(row) = svc.app.db().await?.query_opt("SELECT client_id, sealed, scopes, options FROM auth.providers WHERE name = $1 AND enabled", &[&name]).await? else { return Ok(None) };
        let secret = match row.get::<_, Option<Vec<u8>>>(1) { Some(sealed) => String::from_utf8(svc.app.seal.open(&format!("provider {name}"), &sealed)?).map_err(Error::internal)?, None => String::new() };
        Ok(Some(Self { name: name.into(), client_id: row.get(0), secret, scopes: row.get(2), options: serde_json::from_value(row.get(3)).map_err(Error::internal)? }))
    }
    fn tenant(&self) -> &str { self.options.tenant.as_deref().unwrap_or("common") }
    async fn addresses(&self, svc: &Svc) -> Asked<Addresses> {
        let fixed = |authorize: &str, token: &str, jwks: Option<&str>, scopes: &'static str| Addresses { authorize: authorize.into(), token: token.into(), jwks: jwks.map(Into::into), scopes, basic: false };
        Ok(match self.name.as_str() {
            "google" => fixed("https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token", Some("https://www.googleapis.com/oauth2/v3/certs"), "openid email profile"),
            "github" => fixed("https://github.com/login/oauth/authorize", "https://github.com/login/oauth/access_token", None, "read:user user:email"),
            "discord" => fixed("https://discord.com/oauth2/authorize", "https://discord.com/api/oauth2/token", None, "identify email"),
            "apple" => fixed("https://appleid.apple.com/auth/authorize", "https://appleid.apple.com/auth/token", Some("https://appleid.apple.com/auth/keys"), "name email"),
            "microsoft" => { let base = format!("https://login.microsoftonline.com/{}", self.tenant()); fixed(&format!("{base}/oauth2/v2.0/authorize"), &format!("{base}/oauth2/v2.0/token"), Some(&format!("{base}/discovery/v2.0/keys")), "openid email profile") }
            _ => {
                let found = svc.discovery.document(self.options.issuer.as_deref().ok_or("it has no issuer")?).await?;
                // the standard's own default is Basic
                let basic = found.token_endpoint_auth_methods_supported.as_ref().is_none_or(|all| !all.iter().any(|m| m == "client_secret_post"));
                Addresses { authorize: found.authorization_endpoint, token: found.token_endpoint, jwks: Some(found.jwks_uri), scopes: "openid email profile", basic }
            }
        })
    }
    /// Apple's secret is a short-lived token signed with the key it gave.
    fn client_secret(&self) -> Asked<String> {
        if self.name != "apple" { return Ok(self.secret.clone()); }
        let now = chrono::Utc::now().timestamp();
        let mut head = jsonwebtoken::Header::new(jsonwebtoken::Algorithm::ES256);
        head.kid = self.options.key_id.clone();
        let key = jsonwebtoken::EncodingKey::from_ec_pem(self.secret.as_bytes()).map_err(|_| "the private key cannot be read")?;
        jsonwebtoken::encode(&head, &json!({"iss": self.options.team_id, "iat": now, "exp": now + 300, "aud": "https://appleid.apple.com", "sub": self.client_id}), &key).map_err(|_| "the private key cannot sign".into())
    }
    fn made_by(&self, issuer: &str, claims: &serde_json::Map<String, Value>) -> bool {
        match self.name.as_str() {
            "google" => matches!(issuer, "https://accounts.google.com" | "accounts.google.com"),
            "apple" => issuer == "https://appleid.apple.com",
            "microsoft" => {
                let directory = claims.get("tid").and_then(Value::as_str).unwrap_or_default();
                uuid::Uuid::parse_str(directory).is_ok() && issuer == format!("https://login.microsoftonline.com/{directory}/v2.0")
                    && match self.tenant() { "common" => true, "organizations" => directory != MICROSOFT_PEOPLE, "consumers" => directory == MICROSOFT_PEOPLE, one => directory.eq_ignore_ascii_case(one) }
            }
            _ => self.options.issuer.as_deref().is_some_and(|wanted| wanted.trim_end_matches('/') == issuer.trim_end_matches('/')),
        }
    }
    /// Trades the code for who it is about.
    async fn profile(&self, svc: &Svc, code: &str, state: &str) -> Asked<Profile> {
        let at = self.addresses(svc).await?;
        let (secret, verifier, callback) = (self.client_secret()?, svc.derive("pkce", state), callback(svc, &self.name));
        let mut form = vec![("grant_type", "authorization_code"), ("code", code), ("redirect_uri", &callback), ("code_verifier", &verifier)];
        if !at.basic { form.extend([("client_id", self.client_id.as_str()), ("client_secret", &secret)]); }
        let encode = |text: &str| url::form_urlencoded::byte_serialize(text.as_bytes()).collect::<String>();
        let given = svc.discovery.ask(|http, url| { let request = http.post(url).form(&form); if at.basic { request.basic_auth(encode(&self.client_id), Some(encode(&secret))) } else { request } }, &at.token).await?;
        let text = |value: &Value, name: &str| value.get(name).and_then(Value::as_str).filter(|t| !t.is_empty()).map(str::to_owned);
        if let Some(jwks) = &at.jwks {
            let token = text(&given, "id_token").ok_or("it gave no id_token")?;
            let claims = svc.discovery.claims(&token, jwks, &self.client_id, &svc.derive("nonce", state), |issuer, claims| self.made_by(issuer, claims)).await?;
            let claims = Value::Object(claims);
            // Apple writes "true"; Microsoft lets a directory's admin write any address, and says so only when asked
            let yes = |name: &str| matches!(claims.get(name), Some(Value::Bool(true))) || claims.get(name).and_then(Value::as_str) == Some("true");
            let confirmed = match self.name.as_str() { "microsoft" => claims["tid"] == MICROSOFT_PEOPLE || yes("xms_edov") || claims["xms_edov"] == "1", _ => yes("email_verified") };
            return Ok(Profile { subject: text(&claims, "sub").ok_or("it did not say who this is")?, email: text(&claims, "email"), confirmed, name: text(&claims, "name").unwrap_or_default(), picture: text(&claims, "picture") });
        }
        let access = text(&given, "access_token").ok_or("it gave no access token")?;
        let (person, base) = if self.name == "github" { ("https://api.github.com/user", "") } else { ("https://discord.com/api/users/@me", "https://cdn.discordapp.com/avatars") };
        let person = svc.discovery.ask(|http, url| http.get(url).bearer_auth(&access), person).await?;
        let subject = match person.get("id") { Some(Value::String(id)) if !id.is_empty() => id.clone(), Some(Value::Number(id)) => id.to_string(), _ => return Err("it did not say who this is".into()) };
        if self.name == "discord" {
            let picture = text(&person, "avatar").map(|a| format!("{base}/{subject}/{a}.png"));
            return Ok(Profile { subject, email: text(&person, "email"), confirmed: person["verified"] == json!(true), name: text(&person, "global_name").or_else(|| text(&person, "username")).unwrap_or_default(), picture });
        }
        let emails = svc.discovery.ask(|http, url| http.get(url).bearer_auth(&access), "https://api.github.com/user/emails").await?;
        let main = emails.as_array().and_then(|all| all.iter().find(|e| e["primary"] == json!(true)));
        Ok(Profile { subject, email: main.and_then(|e| text(e, "email")), confirmed: main.is_some_and(|e| e["verified"] == json!(true)), name: text(&person, "name").or_else(|| text(&person, "login")).unwrap_or_default(), picture: text(&person, "avatar_url") })
    }
}
pub fn callback(svc: &Svc, provider: &str) -> String { format!("{}/auth/v1/callback/{provider}", svc.app.settings.public_url) }
fn cookie_name(state: &str) -> String { format!("pb_trip_{}", &sha256(state)[..12]) }

#[derive(Deserialize, Default)] struct Start { redirect_to: Option<String>, link_token: Option<String>, code_challenge: Option<String>, code_challenge_method: Option<String>, response_type: Option<String> }
/// Where someone is sent from, and what they want back.
#[derive(Serialize, Deserialize, Default)] struct Trip { provider: String, to: Option<String>, #[serde(default)] code: bool, challenge: Option<String>, session: Option<String> }

async fn start(svc: Svc, ctx: Open, Path(provider): Path<String>, Query(sent): Query<Start>) -> Response {
    // adding a provider to an account takes a press of a button that says whose account it is: a link from someone else must not do it by itself
    let answer = match &sent.link_token { Some(token) => ask_link(&svc, &provider, token, sent.redirect_to.as_deref()).await, None => leave(&svc, &ctx, &provider, sent, None).await };
    answer.unwrap_or_else(|e| crate::links::refused(&e))
}
async fn ask_link(svc: &Svc, provider: &str, token: &str, to: Option<&str>) -> Result<Response> {
    let client = svc.app.db().await?;
    let code = codes::look(&client, codes::LINK, token).await?;
    let user = User::by_id(&client, &code.user_id.ok_or_else(spent)?).await?.ok_or_else(spent)?;
    let to = to.map(|to| format!("<input type=hidden name=redirect_to value=\"{}\">", escape(to))).unwrap_or_default();
    Ok(page(StatusCode::OK, "Add a way to sign in", &format!("Whoever uses your {provider} account can then sign in as {}.", user.email.as_deref().unwrap_or(&user.username)),
        &format!("<form method=post><input type=hidden name=link_token value=\"{}\">{to}<button>Continue</button></form>", escape(token))))
}
async fn start_link(svc: Svc, ctx: Open, headers: HeaderMap, Path(provider): Path<String>, Form(sent): Form<Start>) -> Response {
    let ours = Url::parse(&svc.app.settings.public_url).map(|u| u.origin().ascii_serialization()).unwrap_or_default();
    let from = headers.get("origin").and_then(|v| v.to_str().ok()).unwrap_or_default();
    let same_site = headers.get("sec-fetch-site").and_then(|v| v.to_str().ok()) == Some("same-origin");
    let run = async {
        if from != ours && !same_site { return Err(Error::forbidden("Open the link from the app again.")); }
        let code = codes::take(&svc.app.db().await?, codes::LINK, sent.link_token.as_deref().ok_or_else(spent)?).await?;
        if code.data["provider"] != json!(provider) { return Err(spent()); }
        leave(&svc, &ctx, &provider, sent, Some((code.user_id.ok_or_else(spent)?, code.data["session"].as_str().map(str::to_owned)))).await
    };
    run.await.unwrap_or_else(|e| crate::links::refused(&e))
}
/// Sends a browser to a provider.
async fn leave(svc: &Svc, ctx: &Ctx, provider: &str, sent: Start, linking: Option<(String, Option<String>)>) -> Result<Response> {
    svc.slow(ctx, "trip", 30)?;
    let to = svc.settings().await?.redirect(sent.redirect_to.as_deref())?.ok_or_else(|| Error::invalid("Say where to come back to: redirect_to, or a site address in the settings.").code("redirect_needed"))?;
    let provider = Provider::load(svc, provider).await?.ok_or_else(|| Error::not_found("This project has no such provider.").code("provider_not_found"))?;
    if let Some(challenge) = &sent.code_challenge && (challenge.len() != 43 || sent.code_challenge_method.as_deref().unwrap_or("S256") != "S256") { return Err(Error::invalid("code_challenge must be an S256 one.")); }
    let at = match provider.addresses(svc).await { Ok(at) => at, Err(error) => { tracing::warn!(provider = provider.name, error, "a provider cannot be used"); return Ok(hand_over(&to, &json!({"error": "provider_unavailable"}))); } };
    let state = kernel::crypto::word(32);
    let trip = Trip { provider: provider.name.clone(), to: Some(to), code: sent.code_challenge.is_some() || sent.response_type.as_deref() == Some("code"), challenge: sent.code_challenge, session: linking.as_ref().and_then(|l| l.1.clone()) };
    codes::put(&svc.app.db().await?, codes::OAUTH, Some(&sha256(&state)), linking.as_ref().map(|l| l.0.as_str()), None, &json!(trip)).await?;
    let mut url = Url::parse(&at.authorize).map_err(Error::internal)?;
    let scopes = if provider.scopes.is_empty() { at.scopes.to_owned() } else { provider.scopes.join(" ") };
    url.query_pairs_mut().append_pair("response_type", "code").append_pair("client_id", &provider.client_id).append_pair("redirect_uri", &callback(svc, &provider.name)).append_pair("scope", &scopes).append_pair("state", &state)
        .append_pair("code_challenge", &challenge_of(&svc.derive("pkce", &state))).append_pair("code_challenge_method", "S256");
    if at.jwks.is_some() { url.query_pairs_mut().append_pair("nonce", &svc.derive("nonce", &state)); }
    // Apple answers with a form from its own site, which a Lax cookie does not travel with
    let apple = provider.name == "apple";
    if apple { url.query_pairs_mut().append_pair("response_mode", "form_post"); }
    let cookie = format!("{}={}; Path=/auth/v1/callback; Max-Age={}; HttpOnly; SameSite={}{}", cookie_name(&state), svc.derive("trip", &state), codes::lifetime(codes::OAUTH), if apple { "None" } else { "Lax" }, if apple || svc.app.settings.public_url.starts_with("https:") { "; Secure" } else { "" });
    Ok(([(SET_COOKIE, cookie), (axum::http::header::CACHE_CONTROL, "no-store".into()), (axum::http::header::REFERRER_POLICY, "no-referrer".into())], Redirect::to(url.as_str())).into_response())
}
fn challenge_of(verifier: &str) -> String { URL_SAFE_NO_PAD.encode(Sha256::digest(verifier.as_bytes())) }

#[derive(Deserialize)] struct Back { code: Option<String>, state: Option<String>, error: Option<String>, user: Option<String> }
async fn back(svc: Svc, ctx: Open, headers: HeaderMap, Path(provider): Path<String>, Query(sent): Query<Back>) -> Response { arrive(&svc, &ctx, &headers, &provider, sent).await }
async fn back_form(svc: Svc, ctx: Open, headers: HeaderMap, Path(provider): Path<String>, Form(sent): Form<Back>) -> Response { arrive(&svc, &ctx, &headers, &provider, sent).await }

async fn arrive(svc: &Svc, ctx: &Ctx, headers: &HeaderMap, provider: &str, sent: Back) -> Response {
    let lost = || Error::invalid("This sign-in took too long or was started in another browser. Go back to the app and try again.").code("invalid_state");
    let begin = async {
        svc.slow(ctx, "trip", 30)?;
        let state = sent.state.clone().filter(|s| s.len() == 43).ok_or_else(lost)?;
        let name = cookie_name(&state);
        let cookie = headers.get_all(COOKIE).iter().filter_map(|v| v.to_str().ok()).flat_map(|v| v.split(';')).filter_map(|c| c.trim().split_once('=')).find(|(k, _)| *k == name).map(|(_, v)| v.to_owned());
        // the browser that left is the one that comes back
        if !cookie.is_some_and(|c| same(&c, &svc.derive("trip", &state))) { return Err(lost()); }
        let found = codes::take(&svc.app.db().await?, codes::OAUTH, &state).await.map_err(|_| lost())?;
        let trip: Trip = serde_json::from_value(found.data).map_err(Error::internal)?;
        if trip.provider != provider { return Err(lost()); }
        Ok((state, trip, found.user_id))
    };
    let (state, trip, linking) = match begin.await { Ok(begun) => begun, Err(error) => return crate::links::refused(&error) };
    // what is allowed may have changed on the way
    let to = match svc.settings().await.and_then(|s| s.redirect(trip.to.as_deref())) { Ok(Some(to)) => to, Ok(None) => return crate::links::refused(&lost()), Err(error) => return crate::links::refused(&error) };
    let mut response = match finish(svc, ctx, provider, &state, &trip, linking, sent).await {
        Ok(Done::Linked) => hand_over(&to, &json!({"linked": provider})),
        Ok(Done::Code(code)) => { let mut url = Url::parse(&to).expect("checked"); url.query_pairs_mut().append_pair("code", &code); hand_over(url.as_str(), &json!({})) }
        Ok(Done::In(answer)) => hand_over(&to, &answer),
        Err(error) => {
            if let Ok(client) = svc.app.db().await { let _ = history::note(&client, ctx, false, Entry { kind: "sign_in", method: &format!("oauth:{provider}"), user: None, email: None, reason: Some(error.code) }).await; }
            let mut answer = json!({"error": error.code});
            if let Some(token) = error.details.as_ref().and_then(|d| d.get("mfa_token")) { answer["mfa_token"] = token.clone(); }
            hand_over(&to, &answer)
        }
    };
    if let Ok(gone) = format!("{}=; Path=/auth/v1/callback; Max-Age=0; HttpOnly", cookie_name(&state)).parse() { response.headers_mut().append(SET_COOKIE, gone); }
    response
}
enum Done { Linked, Code(String), In(Value) }

async fn finish(svc: &Svc, ctx: &Ctx, name: &str, state: &str, trip: &Trip, linking: Option<String>, sent: Back) -> Result<Done> {
    let failed = |why: String| { tracing::warn!(provider = name, why, "a sign-in with a provider did not work"); Error::invalid("The provider did not sign you in.").code("provider_failed") };
    if let Some(error) = &sent.error { return Err(if error == "access_denied" || error.starts_with("user_cancel") { Error::forbidden("You did not agree.").code("access_denied") } else { failed(error.chars().take(100).collect()) }); }
    let provider = Provider::load(svc, name).await?.ok_or_else(|| Error::not_found("This project has no such provider.").code("provider_not_found"))?;
    let mut profile = provider.profile(svc, sent.code.as_deref().ok_or_else(|| failed("no code".into()))?, state).await.map_err(failed)?;
    if profile.name.is_empty() && let Some(user) = sent.user.as_deref().and_then(|u| serde_json::from_str::<Value>(u).ok()) {
        // Apple tells the name once, in the form
        profile.name = [&user["name"]["firstName"], &user["name"]["lastName"]].iter().filter_map(|v| v.as_str()).collect::<Vec<_>>().join(" ");
    }
    if profile.subject.len() > 255 { return Err(failed("a very long subject".into())); }
    let confirmed = profile.confirmed || provider.options.trust_email;
    let email = profile.email.as_deref().and_then(|e| users::email(e).ok());
    let method = format!("oauth:{name}");
    let known: Option<String> = svc.app.db().await?.query_opt("UPDATE auth.identities SET last_sign_in_at = now(), email = coalesce($3, email) WHERE provider = $1 AND subject = $2 RETURNING user_id", &[&name, &profile.subject, &email]).await?.map(|r| r.get(0));

    if let Some(user) = linking {
        if known.as_ref().is_some_and(|k| *k != user) { return Err(Error::conflict("That account belongs to someone else here.").code("identity_already_linked")); }
        let mut client = svc.app.db().await?;
        let tx = client.transaction().await?;
        // whoever asked must still be signed in
        if tx.query_opt("SELECT 1 FROM auth.sessions s JOIN auth.users u ON u.id = s.user_id WHERE s.id = $1 AND u.id = $2 AND s.ended_at IS NULL AND s.expires_at > now() AND u.blocked_at IS NULL", &[&trip.session, &user]).await?.is_none() { return Err(Error::unauthorized("Your session ended in the meantime.").code("session_ended")); }
        if known.is_none() { add_identity(&tx, &user, name, &profile, email.as_deref()).await?; history::note(&tx, ctx, true, Entry { kind: "identity_linked", method: &method, user: Some(&user), email: email.as_deref(), reason: None }).await?; }
        tx.commit().await?;
        svc.app.events.wake();
        return Ok(Done::Linked);
    }
    let user = match known { Some(id) => User::by_id(&svc.app.db().await?, &id).await?.ok_or_else(spent)?, None => newcomer(svc, ctx, name, &profile, email, confirmed, trip).await? };
    user.open()?;
    if user.email_verified_at.is_none() && must_confirm(svc, &*svc.settings().await?) { return Err(Error::forbidden("Confirm your email address first.").code("email_not_verified")); }
    if trip.code && !(user.mfa && svc.settings().await?.mfa.enabled) {
        return Ok(Done::Code(codes::issue(&svc.app.db().await?, codes::EXCHANGE, Some(&user.id), None, &json!({"method": method, "challenge": trip.challenge})).await?));
    }
    svc.sign_in(ctx, &user, Proof { method: &method, aal: "aal1", org: None }).await.map(Done::In)
}
async fn add_identity(client: &impl GenericClient, user: &str, provider: &str, profile: &Profile, email: Option<&str>) -> Result<()> {
    let made = client.execute("INSERT INTO auth.identities (user_id, provider, subject, email, last_sign_in_at) VALUES ($1, $2, $3, $4, now()) ON CONFLICT (provider, subject) DO NOTHING", &[&user, &provider, &profile.subject, &email]).await?;
    if made == 0 { return Err(Error::conflict("That account belongs to someone here already. Try again.").code("identity_already_linked")); }
    Events::emit(client, "auth.identity.linked", &json!({"user_id": user, "provider": provider}), Some(user), 0).await?;
    Ok(())
}
/// Someone whose provider account is new here: theirs is an account with the same address only when both sides know the address is really theirs.
async fn newcomer(svc: &Svc, ctx: &Ctx, provider: &str, profile: &Profile, email: Option<String>, confirmed: bool, trip: &Trip) -> Result<User> {
    let settings = svc.settings().await?;
    let method = format!("oauth:{provider}");
    let email = email.ok_or_else(|| Error::invalid("The provider gave no email address.").code("email_required"))?;
    let known = User::by_email(&svc.app.db().await?, &email).await?;
    let check_mail = || Error::forbidden("Confirm your email address first: a mail is on its way.").code("email_not_verified");
    if let Some(user) = known {
        if confirmed && user.email_verified_at.is_some() {
            let mut client = svc.app.db().await?;
            let tx = client.transaction().await?;
            add_identity(&tx, &user.id, provider, profile, Some(&email)).await?;
            history::note(&tx, ctx, true, Entry { kind: "identity_linked", method: &method, user: Some(&user.id), email: Some(&email), reason: None }).await?;
            tx.commit().await?;
            svc.app.events.wake();
            return User::by_id(&client, &user.id).await?.ok_or_else(spent);
        }
        if confirmed {
            // the address is theirs, the account may be someone else's: a new password through the mail makes it theirs
            crate::mail::not_too_many(svc, &email)?;
            svc.queue_mail(&svc.app.db().await?, "recovery", &email, json!({"redirect_to": trip.to})).await?;
            return Err(check_mail());
        }
        // said the same whether or not there is an account, where nobody gets in without confirming
        if !must_confirm(svc, &settings) { return Err(users::taken()); }
        crate::mail::not_too_many(svc, &email)?;
        svc.queue_mail(&svc.app.db().await?, "account_exists", &email, json!({})).await?;
        return Err(check_mail());
    }
    if !settings.signup_enabled { return Err(Error::forbidden("Signing up is turned off.").code("signup_disabled")); }
    settings.email_refused(&email)?;
    let name: String = profile.name.chars().filter(|c| !c.is_control()).take(200).collect();
    hooks::before_signup(settings.hooks.before_signup.as_deref(), json!({"email": email, "name": name, "user_metadata": {}, "method": method, "ip": ctx.ip})).await?;
    let hold = !confirmed && must_confirm(svc, &settings);
    if hold { crate::mail::not_too_many(svc, &email)?; }
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let user = users::create(&tx, &settings, New { email: Some(email.clone()), name, avatar_url: profile.picture.as_deref().and_then(|p| users::avatar(p).ok()).flatten(), verified: confirmed, method: method.clone(), ..Default::default() }, None).await?;
    add_identity(&tx, &user.id, provider, profile, Some(&email)).await?;
    if hold { svc.queue_mail(&tx, "verify", &email, json!({"redirect_to": trip.to})).await?; }
    tx.commit().await?;
    svc.app.events.wake();
    if hold { return Err(check_mail()); }
    User::by_id(&client, &user.id).await?.ok_or_else(spent)
}

#[derive(Deserialize)] struct Exchange { code: String, code_verifier: Option<String> }
async fn exchange(svc: Svc, ctx: Ctx, Body(sent): Body<Exchange>) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let client = svc.app.db().await?;
    let code = codes::take(&client, codes::EXCHANGE, &sent.code).await?;
    let good = match (code.data["challenge"].as_str(), &sent.code_verifier) { (Some(challenge), Some(verifier)) => same(challenge, &challenge_of(verifier)), (None, None) => true, _ => false };
    if !good { return Err(spent()); }
    let user = User::by_id(&client, &code.user_id.ok_or_else(spent)?).await?.ok_or_else(spent)?;
    drop(client);
    svc.sign_in_whole(&ctx, &user, Proof { method: code.data["method"].as_str().unwrap_or("oauth"), aal: "aal1", org: None }, "You are known.").await.map(Json)
}

#[derive(Deserialize)] struct Link { provider: String, redirect_to: Option<String> }
async fn link(svc: Svc, ctx: Ctx, Query(sent): Query<Link>) -> Result<Json<Value>> {
    let to = svc.settings().await?.redirect(sent.redirect_to.as_deref())?;
    Provider::load(&svc, &sent.provider).await?.ok_or_else(|| Error::not_found("This project has no such provider.").code("provider_not_found"))?;
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    svc.second_step(&ctx, &user)?;
    if user.anonymous { return Err(Error::conflict("A guest makes a full account first.").code("anonymous")); }
    let token = codes::issue(&client, codes::LINK, Some(&user.id), None, &json!({"provider": sent.provider, "session": ctx.user()?.session})).await?;
    let mut url = Url::parse(&format!("{}/auth/v1/authorize/{}", svc.app.settings.public_url, sent.provider)).map_err(Error::internal)?;
    url.query_pairs_mut().append_pair("link_token", &token);
    if let Some(to) = to { url.query_pairs_mut().append_pair("redirect_to", &to); }
    Ok(Json(json!({"url": url.as_str()})))
}
async fn unlink(svc: Svc, ctx: Ctx, Path(id): Path<i64>) -> Result<StatusCode> {
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    svc.second_step(&ctx, &user)?;
    let tx = client.transaction().await?;
    tx.query_one("SELECT 1 FROM auth.users WHERE id = $1 FOR UPDATE", &[&user.id]).await?;
    let Some(row) = tx.query_opt("DELETE FROM auth.identities WHERE id = $1 AND user_id = $2 RETURNING provider", &[&id, &user.id]).await? else { return Err(Error::not_found("There is no such identity.")) };
    users::has_way_in(&tx, &user.id).await?;
    let provider: String = row.get(0);
    history::note(&tx, &ctx, true, Entry::of("identity_unlinked", &provider, &user)).await?;
    Events::emit(&tx, "auth.identity.unlinked", &json!({"user_id": user.id, "provider": provider}), Some(&user.id), 0).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}

/// What an admin says about a provider.
#[derive(Deserialize)]
pub struct Said { pub client_id: Option<String>, /// For Apple, the private key it gave.
    pub client_secret: Option<String>, pub enabled: Option<bool>, pub scopes: Option<Vec<String>>, #[serde(flatten)] pub options: serde_json::Map<String, Value> }
/// Checks what was said against what is there, and gives back what to keep.
pub fn check(svc: &Svc, name: &str, options: Value, has_secret: bool) -> Result<Options> {
    if name.is_empty() || name.len() > 40 || !name.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-') { return Err(unprocessable("A provider's name is lowercase letters, digits and dashes.")); }
    let options: Options = serde_json::from_value(options).map_err(|e| unprocessable(format!("That is not something a provider has: {e}.")))?;
    if !has_secret { return Err(unprocessable("client_secret is needed.")); }
    if let Some(tenant) = &options.tenant && !matches!(tenant.as_str(), "common" | "organizations" | "consumers") && uuid::Uuid::parse_str(tenant).is_err() { return Err(unprocessable("tenant is common, organizations, consumers, or a directory's id.")); }
    if name == "apple" && (options.team_id.is_none() || options.key_id.is_none()) { return Err(unprocessable("Apple needs team_id, key_id, and its private key as client_secret.")); }
    if !KNOWN.contains(&name) { let issuer = options.issuer.as_deref().ok_or_else(|| unprocessable("Say the provider's issuer: the address its sign-in belongs to."))?; kernel::net::check(issuer, svc.app.settings.functions.private_network)?; }
    Ok(options)
}
