//! Organizations' email domains, for whoever runs the project.

use ax1s_http::{Path, Status, delete, get, patch, post};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    orgs::{Domain, DomainSaid, details, roles_of},
    service::{Body, Svc},
};
use crate::engine::{Admin, Json, Result, app::audit};

/// Checks what is said against the organization's roles. A 404 when there is no organization.
async fn check(svc: &Svc, org: i64, said: &DomainSaid) -> Result<()> {
    let org = details(&svc.app.db, org).await?;
    let settings = svc.settings().await?;
    said.check(&roles_of(&svc.app.db, &settings.orgs, org.id).await?).map(drop)
}

/// `GET /auth/v1/manage/orgs/{id}/domains`: all of one organization's.
#[get("/auth/v1/manage/orgs/{id}/domains")]
pub async fn domains(svc: Svc, _: Admin, id: i64) -> Result<Json<Value>> {
    let all = Domain::all(&svc.app.db, id).await?;
    Ok(Json(json!({"data": all.iter().map(Domain::view).collect::<Vec<_>>()})))
}

/// A new one. With `verified` no record is needed.
#[derive(Deserialize)]
pub struct New {
    domain: String,
    #[serde(flatten)]
    said: DomainSaid,
}

/// `POST /auth/v1/manage/orgs/{id}/domains`: gives an organization a domain.
#[post("/auth/v1/manage/orgs/{id}/domains")]
pub async fn add_domain(
    svc: Svc,
    ctx: Admin,
    id: i64,
    Body(new): Body<New>,
) -> Result<(Status, Json<Value>)> {
    check(&svc, id, &new.said).await?;
    let tx = svc.app.db.begin().await?;
    let made = Domain::add(&tx, id, &new.domain, &new.said).await?;
    let about = json!({"domain": made.domain, "verified": new.said.verified});
    audit(&tx, &ctx, "org.domain_added", &id.to_string(), about).await?;
    tx.commit().await?;
    Ok((Status::CREATED, Json(made.view())))
}

/// `PATCH /auth/v1/manage/orgs/{id}/domains/{domain}`: changes one, or says it is proved.
#[patch("/auth/v1/manage/orgs/{id}/domains/{domain}")]
pub async fn change_domain(
    svc: Svc,
    ctx: Admin,
    Path((id, domain)): Path<(i64, String)>,
    Body(said): Body<DomainSaid>,
) -> Result<Json<Value>> {
    check(&svc, id, &said).await?;
    let tx = svc.app.db.begin().await?;
    let now = Domain::find(&tx, id, &domain).await?.change(&tx, id, &said).await?;
    let about = json!({
        "domain": now.domain,
        "verified": said.verified,
        "join": said.join,
        "role": said.role,
    });
    audit(&tx, &ctx, "org.domain_changed", &id.to_string(), about).await?;
    tx.commit().await?;
    Ok(Json(now.view()))
}

/// `POST /auth/v1/manage/orgs/{id}/domains/{domain}/verify`: looks for its record in DNS.
#[post("/auth/v1/manage/orgs/{id}/domains/{domain}/verify")]
pub async fn verify_domain(
    svc: Svc,
    ctx: Admin,
    Path((id, domain)): Path<(i64, String)>,
) -> Result<Json<Value>> {
    let db = &svc.app.db;
    let found = Domain::find(db, id, &domain).await?;
    if found.prove(&svc).await? {
        let about = json!({"domain": found.domain});
        audit(db, &ctx, "org.domain_verified", &id.to_string(), about).await?;
    }
    Ok(Json(Domain::find(db, id, &domain).await?.view()))
}

/// `DELETE /auth/v1/manage/orgs/{id}/domains/{domain}`: takes one away. Its members stay.
#[delete("/auth/v1/manage/orgs/{id}/domains/{domain}")]
pub async fn remove_domain(
    svc: Svc,
    ctx: Admin,
    Path((id, domain)): Path<(i64, String)>,
) -> Result<Status> {
    let tx = svc.app.db.begin().await?;
    let found = Domain::find(&tx, id, &domain).await?;
    found.remove(&tx).await?;
    audit(&tx, &ctx, "org.domain_removed", &id.to_string(), json!({"domain": found.domain}))
        .await?;
    tx.commit().await?;
    Ok(Status::NO_CONTENT)
}
