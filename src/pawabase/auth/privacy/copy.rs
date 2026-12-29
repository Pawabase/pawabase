//! Everything there is about one person, as one JSON document.

use ax1s_db::Sql;
use chrono::Utc;
use serde_json::{Map, Value, json};

use crate::auth::{devices, keys, service::Svc, sessions, users::User};
use crate::engine::{
    Result,
    people::{MOST_ROWS, Person},
};

/// Lists that are one table each: what they are called, and the rows of one person.
const LISTS: [(&str, &str); 4] = [
    (
        "organizations",
        "SELECT jsonb_build_object('name', o.name, 'slug', o.slug, 'role', m.role, 'joined_at', \
            m.joined_at) FROM auth.org_members m JOIN auth.orgs o ON o.id = m.org_id \
            WHERE m.user_id = $1 ORDER BY m.joined_at LIMIT $2",
    ),
    (
        "passkeys",
        "SELECT jsonb_build_object('name', name, 'device_type', device_type, 'created_at', \
            created_at, 'last_used_at', last_used_at) FROM auth.passkeys \
            WHERE user_id = $1 ORDER BY created_at LIMIT $2",
    ),
    (
        "second_steps",
        "SELECT jsonb_build_object('kind', kind, 'created_at', created_at) FROM auth.mfa_factors \
            WHERE user_id = $1 AND confirmed_at IS NOT NULL ORDER BY created_at LIMIT $2",
    ),
    (
        "sign_in_history",
        "SELECT jsonb_build_object('kind', kind, 'method', method, 'success', success, 'reason', \
            reason, 'ip', ip, 'user_agent', user_agent, 'at', at) FROM auth.history \
            WHERE user_id = $1 ORDER BY id DESC LIMIT $2",
    ),
];

/// Gathers it, and how many of each there are. Passwords, keys and other secrets are never in it.
pub async fn copy(svc: &Svc, user: &User) -> Result<(Value, Value)> {
    let db = &svc.app.db;
    let mut lists = Map::new();
    for (name, sql) in LISTS {
        let rows: Vec<Value> = db.values(Sql::numbered(sql, &[&user.id, &MOST_ROWS])).await?;
        lists.insert(name.into(), json!(rows));
    }
    lists.insert("linked_accounts".into(), user.identities.clone());
    lists.insert("sessions".into(), json!(sessions::list(db, &user.id, None).await?));
    lists.insert(
        "devices".into(),
        json!(devices::list(db, "d.user_id = $1", &user.id, MOST_ROWS, None).await?),
    );
    lists.insert(
        "api_keys".into(),
        json!(keys::list(db, "k.user_id = $1", &user.id, MOST_ROWS).await?),
    );
    let who = Person { id: user.id.clone(), email: user.email.clone() };
    lists.extend(svc.app.people.copy(&svc.app, &who).await?);

    let counts: Map<String, Value> = lists
        .iter()
        .map(|(name, rows)| (name.clone(), json!(rows.as_array().map_or(0, Vec::len))))
        .collect();
    let mut all = Map::from_iter([
        ("exported_at".to_owned(), json!(Utc::now())),
        ("profile".to_owned(), user.admin_view()),
    ]);
    all.extend(lists);
    all.insert(
        "not_included".into(),
        json!([
            "Passwords, keys and other secrets.",
            "Rows in the project's own tables, and files.",
            format!("More than {MOST_ROWS} rows of one kind: the newest are here."),
        ]),
    );
    Ok((Value::Object(all), Value::Object(counts)))
}
