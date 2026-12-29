//! Writing one of our mails, at the moment it is sent.
//!
//! Whether there is anyone to write to is found out here and not while the request waits, so an
//! answer's time does not tell who has an account.

use ax1s_db::{Record, Sql, sql};
use std::collections::HashMap;

use crate::engine::{
    Error, Result,
    crypto::{sha256, word},
};
use serde_json::{Value, json};

use super::letter::Letter;
use crate::auth::{codes, service::Svc, templates, users::User};

impl Svc {
    /// The address of the page a mail opens.
    fn link(&self, kind: &str, token: &str, redirect: Option<&str>) -> String {
        let mut query = url::form_urlencoded::Serializer::new(String::new());
        query.append_pair("token", token);
        if let Some(to) = redirect {
            query.append_pair("redirect_to", to);
        }
        format!("{}/auth/v1/links/{kind}?{}", self.app.settings.public_url, query.finish())
    }

    /// Writes one of our mails, or nothing when it is about someone who is not here.
    pub async fn write(&self, to: &str, about: &Value) -> Result<Option<Letter>> {
        let settings = self.settings().await?;
        let db = &self.app.db;
        let text = |name: &str| about.get(name).and_then(Value::as_str);
        let redirect = text("redirect_to");
        let mut values = HashMap::from([
            ("email", to.to_owned()),
            ("project", settings.project_name.clone()),
            ("site", settings.site_url.clone()),
        ]);
        let what = text("what").unwrap_or_default();
        let mut template = what;
        let link =
            |values: &mut HashMap<&str, String>, purpose: &str, kind: &str, token: String| {
                values.insert("link", self.link(kind, &token, redirect));
                values.insert("minutes", (codes::lifetime(purpose) / 60).to_string());
                values.insert("token", token);
            };
        match what {
            // the sign-up waits in a code: the account is made when the address is confirmed
            "signup" => {
                template = "verify";
                let code = text("code").unwrap_or_default();
                if User::by_email(db, to).await?.is_some() {
                    db.run(sql!("DELETE FROM auth.codes WHERE id = {code}")).await?;
                    template = "account_exists";
                } else {
                    let token = word(32);
                    if db
                        .run(sql!(
                            "UPDATE auth.codes SET hash = {sha256(&token)} \
                                WHERE id = {code} AND used_at IS NULL \
                                AND expires_at > now()"
                        ))
                        .await?
                        == 0
                    {
                        return Ok(None);
                    }
                    link(&mut values, codes::SIGNUP, "verify", token);
                }
            }
            "verify" => match User::by_email(db, to).await? {
                Some(user) if user.email_verified_at.is_none() && user.blocked_at.is_none() => {
                    link(
                        &mut values,
                        codes::VERIFY,
                        "verify",
                        codes::issue(
                            db,
                            codes::VERIFY,
                            Some(&user.id),
                            Some(to),
                            &codes::nothing(),
                        )
                        .await?,
                    )
                }
                Some(_) => return Ok(None),
                None => {
                    let waiting = db
                        .all::<Record>(sql!(
                            "SELECT data, user_id FROM auth.codes \
                                WHERE email = {to} AND purpose = {codes::SIGNUP} \
                                AND used_at IS NULL AND expires_at > now() \
                                ORDER BY id DESC LIMIT 10"
                        ))
                        .await?;
                    let Some(latest) = waiting.first() else {
                        return Ok(None);
                    };
                    let (mut data, mut user): (Value, Option<String>) =
                        (latest.get(0), latest.get(1));
                    // more than one sign-up waits, maybe not all by the same person: whoever
                    // confirms gets an account of their own and chooses a password then
                    if waiting.iter().any(|w| {
                        w.get::<_, Value>(0)["password"] != data["password"]
                            || w.get::<_, Option<String>>(1) != user
                    }) {
                        data = codes::nothing();
                        user = None;
                    }
                    link(
                        &mut values,
                        codes::SIGNUP,
                        "verify",
                        codes::issue(db, codes::SIGNUP, user.as_deref(), Some(to), &data).await?,
                    );
                }
            },
            "magic" | "email_code" => {
                let known = User::by_email(db, to).await?;
                let welcome = match &known {
                    Some(user) => user.blocked_at.is_none(),
                    None => {
                        about["create"] == json!(true)
                            && settings.signup_enabled
                            && settings.email_refused(to).is_ok()
                    }
                };
                if !welcome {
                    return Ok(None);
                }
                let data = json!({"create": known.is_none()});
                if what == "magic" {
                    link(
                        &mut values,
                        codes::MAGIC,
                        "magic",
                        codes::issue(db, codes::MAGIC, None, Some(to), &data).await?,
                    );
                } else {
                    values.insert("code", self.new_digits(db, codes::EMAIL_CODE, to, &data).await?);
                    values.insert("minutes", (codes::lifetime(codes::EMAIL_CODE) / 60).to_string());
                }
            }
            "recovery" => match User::by_email(db, to).await?.filter(|u| u.blocked_at.is_none()) {
                Some(user) => link(
                    &mut values,
                    codes::RECOVERY,
                    "recovery",
                    codes::issue(db, codes::RECOVERY, Some(&user.id), Some(to), &codes::nothing())
                        .await?,
                ),
                None => return Ok(None),
            },
            "email_change" => {
                if User::by_email(db, to).await?.is_some() {
                    return Ok(None);
                }
                link(
                    &mut values,
                    codes::EMAIL_CHANGE,
                    "email_change",
                    codes::issue(
                        db,
                        codes::EMAIL_CHANGE,
                        text("user_id"),
                        Some(to),
                        &codes::nothing(),
                    )
                    .await?,
                );
            }
            "mfa_code" => {
                values.insert(
                    "code",
                    self.new_digits(
                        db,
                        codes::MFA_EMAIL,
                        text("user_id").unwrap_or_default(),
                        &codes::nothing(),
                    )
                    .await?,
                );
                values.insert("minutes", (codes::lifetime(codes::MFA_EMAIL) / 60).to_string());
            }
            "invitation" => {
                let token = word(32);
                let sql = "UPDATE auth.org_invitations i \
                    SET hash = $2 FROM auth.orgs o \
                    WHERE i.id = $1 AND o.id = i.org_id \
                    AND i.accepted_at IS NULL AND i.revoked_at IS NULL \
                    AND i.expires_at > now() RETURNING o.name, i.role";
                let Some(row) = db
                    .maybe::<Record>(Sql::numbered(
                        sql,
                        &[&about["invitation"].as_i64().unwrap_or(0), &sha256(&token)],
                    ))
                    .await?
                else {
                    return Ok(None);
                };
                values.insert("organization", row.get(0));
                values.insert("role", row.get(1));
                values.insert(
                    "link",
                    match redirect {
                        Some(to) => {
                            let mut url = url::Url::parse(to).map_err(Error::internal)?;
                            url.query_pairs_mut().append_pair("invitation_token", &token);
                            url.into()
                        }
                        None => self.link("invite", &token, None),
                    },
                );
                values.insert("token", token);
            }
            "new_device" => {
                values.insert("device", text("device").unwrap_or("a new device").to_owned());
            }
            _ => {}
        }
        let letter = templates::load(db, template).await?.0.fill(&values);
        Ok(Some(Letter {
            what: template.into(),
            subject: letter.subject,
            text: letter.text,
            html: letter.html,
        }))
    }
}
