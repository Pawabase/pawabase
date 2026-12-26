//! Invitations: asking somebody into an organization by mail.

use kernel::jobs::{Jobs, NewJob};
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::{Answer, done, nothing};
use crate::client::Studio;
use crate::people::orgs::Done;
use crate::people::orgs::members::{asked_role, ensure_role};
use crate::request::text;

/// An invitation nobody took yet and that still can be.
const INVITED: &str = "i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now()";

/// The open invitations of one organization, or of all.
pub async fn invitations(studio: &Studio, org: Option<i64>) -> Result<Vec<Value>> {
    studio
        .rows(
            &format!(
                "SELECT jsonb_build_object('id', i.id, 'email', i.email, \
             'org', o.slug, 'org_name', o.name, 'role', i.role, 'created_at', i.created_at, \
             'expires_at', i.expires_at) FROM auth.org_invitations i JOIN auth.orgs o ON o.id \
             = i.org_id WHERE {INVITED} AND ($1::bigint IS NULL OR o.id = $1) ORDER BY i.id \
             DESC LIMIT 500"
            ),
            &[&org],
        )
        .await
}

/// Invites an address. An invitation it already had ends, so only the link of the last mail works.
pub async fn invite(studio: &Studio, id: i64, body: Value) -> Result<Done> {
    let (email, role) = (
        text(&body, "email").trim().to_lowercase(),
        asked_role(&body),
    );
    if !email.contains('@') {
        return Err(Error::invalid("A valid email address is needed."));
    }
    ensure_role(studio, id, &role).await?;
    let client = studio.db().await?;
    if client
        .query_opt(
            "SELECT 1 FROM auth.org_members m JOIN auth.users u ON u.id \
             = m.user_id WHERE m.org_id = $1 AND lower(u.email) = $2",
            &[&id, &email],
        )
        .await?
        .is_some()
    {
        return Err(Error::conflict("They are a member already.").code("already_exists"));
    }
    client
        .execute(
            "UPDATE auth.org_invitations SET revoked_at = now() WHERE \
             org_id = $1 AND lower(email) = $2 AND accepted_at IS NULL AND revoked_at IS NULL",
            &[&id, &email],
        )
        .await?;
    let made: i64 = client
        .query_one(
            "INSERT INTO auth.org_invitations (org_id, email, role, \
             invited_by, expires_at) VALUES ($1, $2, $3, 'admin', now() + interval '7 days') \
             RETURNING id",
            &[&id, &email, &role],
        )
        .await?
        .get(0);
    drop(client);
    invite_mail(
        studio,
        made,
        &email,
        body["redirect_to"].as_str().filter(|r| !r.is_empty()),
    )
    .await?;
    Ok(("member.invited", email, json!({"role": role})))
}

/// Takes an invitation back.
pub async fn revoke(studio: &Studio, id: &str) -> Result<Answer> {
    let id: i64 = id.parse().map_err(|_| nothing())?;
    let email = studio
        .row(
            &format!(
                "UPDATE auth.org_invitations i SET revoked_at = now() WHERE \
             i.id = $1 AND {INVITED} RETURNING to_jsonb(i.email)"
            ),
            &[&id],
        )
        .await?
        .ok_or_else(|| Error::not_found("That invitation is not open any more."))?;
    studio
        .audit(
            "invitation.revoked",
            email.as_str().unwrap_or_default(),
            json!({}),
        )
        .await?;
    done()
}

/// Sends an invitation again, good for another week.
pub async fn resend(studio: &Studio, id: &str) -> Result<Answer> {
    let id: i64 = id.parse().map_err(|_| nothing())?;
    let email = studio
        .row(
            &format!(
                "UPDATE auth.org_invitations i SET expires_at = now() + \
             interval '7 days' WHERE i.id = $1 AND {INVITED} RETURNING to_jsonb(i.email)"
            ),
            &[&id],
        )
        .await?
        .ok_or_else(|| Error::not_found("That invitation is not open any more."))?;
    invite_mail(studio, id, email.as_str().unwrap_or_default(), None).await?;
    done()
}

/// Queues the mail of an invitation. The sign-in part writes it when its turn comes, with a link made then: the link itself is not kept in the queue.
async fn invite_mail(studio: &Studio, id: i64, email: &str, redirect: Option<&str>) -> Result<()> {
    let payload = json!({"what": "invitation", "invitation": id, "redirect_to": redirect});
    Jobs::enqueue(
        &studio.db().await?,
        &NewJob {
            started_by: "auth".into(),
            ..NewJob::new("auth_mail", email, payload)
        },
    )
    .await?;
    studio.app.jobs.wake();
    Ok(())
}
