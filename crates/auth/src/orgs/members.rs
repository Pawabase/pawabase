//! Members: listing them, and the rules for changing them.

use chrono::{DateTime, Utc};
use deadpool_postgres::{GenericClient, Object};
use kernel::{Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use super::{
    access::Access,
    details::Details,
    roles::{OWNER, Role},
};
use crate::{
    config,
    service::{Paging, like},
};

/// What a list of members can be narrowed down to.
#[derive(Deserialize)]
pub struct Find {
    pub q: Option<String>,
    pub role: Option<String>,
    #[serde(flatten)]
    pub paging: Paging,
}

/// A page of members, of the whole organization or of one team.
pub async fn members_of(
    client: &Object,
    org: i64,
    team: Option<&str>,
    find: &Find,
) -> Result<Value> {
    let (page, per_page) = find.paging.read();
    let q = find.q.as_deref().filter(|q| !q.is_empty()).map(like);
    let rows = client
        .query(
            "SELECT u.id, u.email, u.name, m.role, u.avatar_url, \
                ARRAY(SELECT t.team FROM auth.org_team_members t WHERE t.org_id = m.org_id \
                AND t.user_id = u.id ORDER BY 1), m.joined_at, count(*) OVER () \
                FROM auth.org_members m JOIN auth.users u ON u.id = m.user_id \
                WHERE m.org_id = $1 AND ($2::text IS NULL OR u.email ILIKE $2 OR u.name ILIKE \
                $2) AND ($3::text IS NULL OR m.role = $3) \
                AND ($4::text IS NULL OR EXISTS (SELECT 1 FROM auth.org_team_members t WHERE \
                t.org_id = m.org_id AND t.user_id = m.user_id AND t.team = $4)) \
                ORDER BY m.joined_at, u.id LIMIT $5 OFFSET $6",
            &[
                &org,
                &q,
                &find.role,
                &team,
                &per_page,
                &((page - 1) * per_page),
            ],
        )
        .await?;
    let data: Vec<Value> = rows
        .iter()
        .map(|row| {
            json!({
                "user_id": row.get::<_, String>(0),
                "email": row.get::<_, Option<String>>(1),
                "name": row.get::<_, String>(2),
                "role": row.get::<_, String>(3),
                "avatar_url": row.get::<_, Option<String>>(4),
                "teams": row.get::<_, Vec<String>>(5),
                "joined_at": row.get::<_, DateTime<Utc>>(6),
            })
        })
        .collect();
    Ok(json!({
        "page": page,
        "per_page": per_page,
        "total": rows.first().map_or(0, |row| row.get::<_, i64>(7)),
        "data": data,
    }))
}

/// The role a member has, or a 404.
pub async fn role_held(client: &impl GenericClient, org: i64, user: &str) -> Result<String> {
    Ok(client
        .query_opt(
            "SELECT role FROM auth.org_members WHERE org_id = $1 AND user_id = $2",
            &[&org, &user],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such member."))?
        .get(0))
}

/// Refuses leaving an organization without an owner. Hold it first.
pub async fn another_owner(client: &impl GenericClient, org: i64, user: &str) -> Result<()> {
    let left: bool = client
        .query_one(
            "SELECT EXISTS (SELECT 1 FROM auth.org_members WHERE org_id = $1 AND role = \
                $2 AND user_id <> $3)",
            &[&org, &OWNER, &user],
        )
        .await?
        .get(0);
    if left {
        Ok(())
    } else {
        Err(
            Error::conflict("This is the only owner: make someone else one first.")
                .code("last_owner"),
        )
    }
}

/// Whether someone may change a member with this role: nobody changes who may do more than they
/// may.
pub fn may_change(
    access: &Access,
    settings: &config::Settings,
    roles: &[Role],
    held: &str,
) -> Result<()> {
    match roles.iter().find(|role| role.key == held) {
        Some(role) => access.may_give(&settings.orgs, role),
        None => Ok(()),
    }
}

/// Refuses one more member when every seat is taken. Hold the organization first.
pub async fn seat(client: &impl GenericClient, org: &Details) -> Result<()> {
    let Some(most) = org.max_members else {
        return Ok(());
    };
    let taken: i64 = client
        .query_one(
            "SELECT count(*) FROM auth.org_members WHERE org_id = $1",
            &[&org.id],
        )
        .await?
        .get(0);
    if taken < i64::from(most) {
        Ok(())
    } else {
        Err(Error::conflict("Every seat in this organization is taken.").code("seat_limit"))
    }
}
