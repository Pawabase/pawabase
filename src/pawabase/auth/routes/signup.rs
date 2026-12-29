//! New accounts.

use crate::engine::Json;
use crate::engine::{Ctx, Error, Result};
use ax1s_db::{Record, sql};
use ax1s_http::{IntoResponse, Response, Status, post};
use chrono::Utc;
use serde::Deserialize;
use serde_json::{Map, Value, json};

use crate::auth::{
    codes, hooks,
    mail::{must_confirm, not_too_many},
    orgs::Home,
    service::{Body, Svc},
    sessions::Proof,
    signup::phone,
    users::{self, New},
};

/// Who signs up.
#[derive(Deserialize)]
pub struct SignUp {
    email: String,
    password: String,
    username: Option<String>,
    #[serde(default)]
    name: String,
    #[serde(default)]
    data: Map<String, Value>,
    redirect_to: Option<String>,
    /// Yes to every document that has to be accepted.
    #[serde(default)]
    accepted_terms: bool,
    phone: Option<String>,
}

/// `POST /auth/v1/signup`: makes an account.
///
/// Where addresses must be confirmed, the account waits until that is done, and the answer is the
/// same whether or not the address has one already. Otherwise a session comes back.
#[post("/auth/v1/signup")]
pub async fn sign_up(svc: Svc, ctx: Ctx, Body(sent): Body<SignUp>) -> Result<Response> {
    svc.slow(&ctx, "signup", 20)?;
    let settings = svc.settings().await?;
    if !settings.signup_enabled || !settings.methods.password {
        return Err(Error::forbidden("Signing up is turned off.").code("signup_disabled"));
    }
    let email = users::email(&sent.email)?;
    let redirect = settings.redirect(sent.redirect_to.as_deref())?;
    settings.terms.check(sent.accepted_terms)?;
    users::metadata(&json!(sent.data))?;
    let mut given = sent.data;
    for (key, value) in
        [("name", Some(sent.name)), ("username", sent.username), ("phone", sent.phone)]
    {
        if let Some(value) = value.filter(|v| !v.is_empty()) {
            given.insert(key.into(), value.into());
        }
    }
    // these are asked for or not, and kept either way
    let own = |key: &str| given.get(key).and_then(Value::as_str).map(str::to_owned);
    let (own_name, own_username, own_phone) = (own("name"), own("username"), own("phone"));
    let mut answers = settings.signup_form.collect(given)?;
    for key in ["name", "username", "phone"] {
        answers.data.remove(key);
    }
    let name = users::name(&answers.name.or(own_name).unwrap_or_default())?;
    let username = answers.username.or(own_username).as_deref().map(users::username).transpose()?;
    let phone = answers.phone.or(own_phone.as_deref().and_then(phone));
    let data = Value::Object(answers.data);
    settings.email_refused(&email)?;
    if let Some(home) = Home::of(&svc.app.db, Some(&email)).await? {
        home.allows("password")?;
    }
    // judged here too, so that nobody asks a function about a sign-up that cannot be
    settings.password_policy.check(&sent.password, &email)?;
    not_too_many(&svc, &email)?;
    hooks::before_signup(
        settings.hooks.before_signup.as_deref(),
        json!({
            "email": email,
            "name": name,
            "user_metadata": data,
            "method": "password",
            "ip": ctx.ip,
        }),
    )
    .await?;
    if let Some(name) = &username
        && svc
            .app
            .db
            .maybe::<Record>(sql!("SELECT 1 FROM auth.users WHERE lower(username) = {name}"))
            .await?
            .is_some()
    {
        return Err(Error::conflict("That username is taken.")
            .code("username_taken")
            .details(json!([{"field": "username", "message": "is taken"}])));
    }
    if let Some(phone) = &phone
        && svc
            .app
            .db
            .maybe::<Record>(sql!("SELECT 1 FROM auth.users WHERE phone = {phone}"))
            .await?
            .is_some()
    {
        return Err(Error::conflict("That phone number is taken.")
            .code("phone_taken")
            .details(json!([{"field": "phone", "message": "is taken"}])));
    }
    let hash = svc.new_hash(&settings, &sent.password, &email, None).await?;
    if must_confirm(&svc, &settings) {
        // the account is made when the address is confirmed; until then the same is done and said
        // whether or not there is one
        let (id, username) =
            (users::new_id(), username.unwrap_or_else(|| users::made_up_username(&email)));
        let db = &svc.app.db;
        let tx = db.begin().await?;
        let waiting = codes::put(
            &tx,
            codes::SIGNUP,
            None,
            None,
            Some(&email),
            &json!({
                "id": id,
                "password": hash,
                "username": username,
                "name": name,
                "user_metadata": data,
                "app_metadata": settings.terms.accepted(),
                "phone": phone,
            }),
        )
        .await?;
        svc.queue_mail(&tx, "signup", &email, json!({"code": waiting, "redirect_to": redirect}))
            .await?;
        tx.commit().await?;
        let user = json!({
            "id": id,
            "email": email,
            "username": username,
            "name": name,
            "avatar_url": null,
            "email_verified": false,
            "email_verified_at": null,
            "user_metadata": data,
            "app_metadata": {},
            "roles": [],
            "mfa_enabled": false,
            "is_anonymous": false,
            "identities": [],
            "created_at": Utc::now(),
            "last_sign_in_at": null,
        });
        return Ok((
            Status::CREATED,
            Json(json!({"user": user, "session": null, "verification_required": true})),
        )
            .into_response());
    }
    let db = &svc.app.db;
    let tx = db.begin().await?;
    let user = users::create(
        &tx,
        &settings,
        New {
            email: Some(email.clone()),
            password_hash: Some(hash),
            username,
            name,
            user_metadata: data,
            app_metadata: settings.terms.accepted(),
            phone,
            method: "password".into(),
            ..Default::default()
        },
        None,
    )
    .await?;
    if svc.app.can_mail() {
        svc.queue_mail(&tx, "verify", &email, json!({"redirect_to": redirect})).await?;
    }
    tx.commit().await?;
    drop(db);
    svc.app.events.wake();
    let mut answer =
        svc.sign_in(&ctx, &user, Proof { method: "password", aal: "aal1", org: None }).await?;
    answer["verification_required"] = json!(false);
    Ok((Status::CREATED, Json(answer)).into_response())
}
