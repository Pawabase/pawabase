//! Copying people. They keep their ids, so the rows that name them still do, and their passwords:
//! Supabase's are bcrypt, which signing in here takes too.

use ax1s_db::{Record, sql};
use serde_json::{Value, json};

use super::{Move, Went};
use crate::engine::Result;
use crate::studio::import::plan::there;

const AT_ONCE: i64 = 500;

/// Their names for providers that have others here.
fn provider(name: &str) -> &str {
    match name {
        "azure" => "microsoft",
        "linkedin_oidc" => "linkedin",
        same => same,
    }
}

/// An authenticator's secret as it is written for people.
fn base32(text: &str) -> Option<Vec<u8>> {
    let (mut bits, mut held, mut bytes) = (0u32, 0, Vec::new());
    for c in text.trim_end_matches('=').bytes() {
        let value = match c.to_ascii_uppercase() {
            c @ b'A'..=b'Z' => c - b'A',
            c @ b'2'..=b'7' => c - b'2' + 26,
            _ => return None,
        };
        bits = bits << 5 | u32::from(value);
        held += 5;
        if held >= 8 {
            held -= 8;
            bytes.push((bits >> held) as u8);
        }
    }
    (!bytes.is_empty()).then_some(bytes)
}

fn person(row: &Value) -> Value {
    let text = |value: &Value| value.as_str().map(str::trim).unwrap_or_default().to_owned();
    let id = text(&row["id"]);
    let said = &row["raw_user_meta_data"];
    let mut app = row["raw_app_meta_data"].as_object().cloned().unwrap_or_default();
    app.retain(|name, _| name != "provider" && name != "providers");
    let email = text(&row["email"]).to_lowercase();
    let phone = text(&row["phone"]);
    let start: String = email
        .split('@')
        .next()
        .unwrap_or_default()
        .chars()
        .filter(|c| c.is_ascii_alphanumeric())
        .take(20)
        .collect();
    let picture = [&said["avatar_url"], &said["picture"]]
        .into_iter()
        .map(text)
        .find(|url| url.starts_with("https://"));
    let name = [&said["full_name"], &said["name"]].into_iter().map(text).find(|n| !n.is_empty());
    let password = text(&row["encrypted_password"]);
    json!({
        "id": id,
        // an account has an address, also when only its number is known
        "email": if email.is_empty() { format!("{id}@phone.invalid") } else { email },
        "username": format!("{start}_{}", id.replace('-', "")),
        "name": name.unwrap_or_default().chars().take(200).collect::<String>(),
        "avatar_url": picture,
        "password": password.starts_with("$2").then_some(password),
        "email_verified_at": row["email_confirmed_at"],
        "user_metadata": if said.is_object() { said.clone() } else { json!({}) },
        "app_metadata": app,
        "blocked": row["blocked"],
        "phone": (!phone.is_empty()).then(|| format!("+{}", phone.trim_start_matches('+'))),
        "created_at": row["created_at"],
        "last_sign_in_at": row["last_sign_in_at"],
    })
}

impl Move {
    pub(super) async fn people(&mut self) -> Result<Went> {
        if !there(&self.source, "auth.users").await? {
            return Ok(Went::Done);
        }
        let last = self.place.as_str().unwrap_or("00000000-0000-0000-0000-000000000000").to_owned();
        let rows: Vec<Value> = self
            .source
            .values(sql!(
                "SELECT to_jsonb(u) || jsonb_build_object('blocked', coalesce(
                        (to_jsonb(u) ->> 'banned_until')::timestamptz > now(), false))
                FROM auth.users u WHERE u.id > {last}::text::uuid
                    AND to_jsonb(u) ->> 'deleted_at' IS NULL
                    AND NOT coalesce((to_jsonb(u) ->> 'is_anonymous')::boolean, false)
                ORDER BY u.id LIMIT {AT_ONCE}"
            ))
            .await?;
        let Some(next) = rows.last().and_then(|row| row["id"].as_str()) else {
            return Ok(Went::Done);
        };
        self.place = json!(next);
        let ids: Vec<String> =
            rows.iter().filter_map(|row| row["id"].as_str().map(Into::into)).collect();
        let people: Value = rows.iter().map(person).collect();
        let tx = self.studio.app.db.begin().await?;
        let made: Vec<String> = tx
            .values(sql!(
                "INSERT INTO auth.users (id, email, username, name, avatar_url, password,
                    email_verified_at, user_metadata, app_metadata, blocked_at, phone, created_at,
                    last_sign_in_at)
                SELECT id, email, username, name, avatar_url, password, email_verified_at,
                    user_metadata, app_metadata, CASE WHEN blocked THEN now() END, phone,
                    coalesce(created_at, now()), last_sign_in_at
                FROM jsonb_to_recordset({people}) AS p(id text, email text, username text,
                    name text, avatar_url text, password text, email_verified_at timestamptz,
                    user_metadata jsonb, app_metadata jsonb, blocked boolean, phone text,
                    created_at timestamptz, last_sign_in_at timestamptz)
                ON CONFLICT DO NOTHING RETURNING id"
            ))
            .await?;
        // the role a rule asks for, as projects keep it
        tx.run(sql!(
            "INSERT INTO auth.user_roles (user_id, role) SELECT u.id, r.key FROM auth.users u
                JOIN auth.roles r ON r.key = u.app_metadata ->> 'role'
                    OR u.app_metadata -> 'roles' ? r.key
                WHERE u.id = ANY({made}) ON CONFLICT DO NOTHING"
        ))
        .await?;
        self.accounts(&tx, &made).await?;
        self.factors(&tx, &made).await?;
        let known: i64 =
            tx.value(sql!("SELECT count(*) FROM auth.users WHERE id = ANY({ids})")).await?;
        tx.commit().await?;
        let left = rows.len() as i64 - known;
        if left > 0 {
            let text = format!(
                "{left} were left out: someone here has the same address or number already"
            );
            self.warn("users", text);
        }
        let created = self.results["users"]["created"].as_i64().unwrap_or(0) + made.len() as i64;
        self.results["users"]["created"] = json!(created);
        self.progress("users", rows.len() as i64, self.plan.users);
        Ok(Went::On)
    }

    /// Their accounts at Google and the like.
    async fn accounts(&self, tx: &ax1s_db::Tx, people: &[String]) -> Result<()> {
        if people.is_empty() || !there(&self.source, "auth.identities").await? {
            return Ok(());
        }
        let found: Vec<Value> = self
            .source
            .values(sql!(
                "SELECT jsonb_build_object('user_id', i.user_id, 'provider', i.provider,
                    'subject', coalesce(to_jsonb(i) ->> 'provider_id', i.identity_data ->> 'sub'),
                    'email', i.identity_data ->> 'email')
                FROM auth.identities i WHERE i.user_id::text = ANY({people})
                    AND i.provider NOT IN ('email', 'phone')"
            ))
            .await?;
        let accounts: Value = found
            .into_iter()
            .filter(|one| one["subject"].is_string())
            .map(|mut one| {
                one["provider"] = json!(provider(one["provider"].as_str().unwrap_or_default()));
                one
            })
            .collect();
        tx.run(sql!(
            "INSERT INTO auth.identities (user_id, provider, subject, email)
                SELECT user_id, provider, subject, email FROM jsonb_to_recordset({accounts})
                    AS a(user_id text, provider text, subject text, email text)
                ON CONFLICT DO NOTHING"
        ))
        .await?;
        Ok(())
    }

    /// Their authenticator apps, so that a second step stays one.
    async fn factors(&self, tx: &ax1s_db::Tx, people: &[String]) -> Result<()> {
        if people.is_empty() || !there(&self.source, "auth.mfa_factors").await? {
            return Ok(());
        }
        let found: Vec<Record> = self
            .source
            .all(sql!(
                "SELECT DISTINCT ON (f.user_id) f.user_id::text, to_jsonb(f) ->> 'secret'
                FROM auth.mfa_factors f WHERE f.user_id::text = ANY({people})
                    AND f.factor_type::text = 'totp' AND f.status::text = 'verified'
                ORDER BY f.user_id, f.created_at DESC"
            ))
            .await?;
        for row in found {
            let (user, secret): (String, Option<String>) = (row.get(0), row.get(1));
            let Some(secret) = secret.as_deref().and_then(base32) else { continue };
            let sealed = self.studio.app.seal.seal("totp", &secret);
            tx.run(sql!(
                "INSERT INTO auth.mfa_factors (id, user_id, kind, sealed, confirmed_at)
                    VALUES ({crate::engine::id()}, {user}, 'totp', {sealed}, now())
                    ON CONFLICT DO NOTHING"
            ))
            .await?;
        }
        Ok(())
    }
}

#[test]
fn reads_base32() {
    assert_eq!(base32("MZXW6YTBOI======").as_deref(), Some(&b"foobar"[..]));
    assert_eq!((base32("not base 32!"), base32("")), (None, None));
}
