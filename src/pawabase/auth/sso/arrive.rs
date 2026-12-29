//! Someone comes back from their organization's sign-in.

use ax1s_db::{Record, sql};
use serde_json::json;

use super::Connection;
use crate::auth::{
    codes::spent,
    history::{self, Entry},
    hooks,
    oauth::{Profile, add_identity},
    orgs::{Details, OWNER, SSO, details, domain_of, note},
    service::Svc,
    sessions,
    users::{self, New, User},
};
use crate::engine::{Ctx, Error, Result};

/// Finds or makes their account, and their place in the organization. Gives back which
/// organization the session is to be in.
///
/// Neither the project's rules about who may sign up nor a confirmed address stand in the way: an
/// admin set this connection up, and the domain is proved.
pub async fn arrive(
    svc: &Svc,
    ctx: &Ctx,
    connection: &Connection,
    profile: &Profile,
) -> Result<(User, Option<String>)> {
    let email =
        profile.email.as_deref().and_then(|email| users::email(email).ok()).ok_or_else(|| {
            Error::invalid("The provider gave no email address.").code("email_required")
        })?;
    let org = details(&svc.app.db, connection.org).await?;
    if org.suspended_at.is_some() {
        return Err(Error::conflict("This organization is suspended.").code("org_suspended"));
    }
    ours(svc, &org, Some(&email)).await?;
    if !profile.confirmed && !connection.trust_email {
        return Err(Error::forbidden("The provider does not say this address is confirmed.")
            .code("email_not_verified"));
    }
    let known: Option<String> = svc
        .app
        .db
        .maybe_value(sql!(
            "UPDATE auth.identities SET last_sign_in_at = now(), email = {email} \
                WHERE provider = {connection.name} AND subject = {profile.subject} \
                RETURNING user_id"
        ))
        .await?;
    let user = match known {
        Some(id) => {
            let user = User::by_id(&svc.app.db, &id).await?.ok_or_else(spent)?;
            // someone who left and took their account along to another address
            ours(svc, &org, user.email.as_deref()).await?;
            user
        }
        None => newcomer(svc, ctx, connection, profile, &email).await?,
    };
    user.open()?;
    place(svc, connection, &org, &user, profile).await?;
    // where members need a second step, whoever has none signs in outside it, and can set one up
    let inside = !org.require_mfa || user.mfa;
    Ok((user, inside.then_some(org.slug)))
}

/// Refuses an address that is not at one of the organization's proved domains.
async fn ours(svc: &Svc, org: &Details, email: Option<&str>) -> Result<()> {
    let domain = email.and_then(domain_of);
    let found = sql!(
        "SELECT 1 FROM auth.org_domains WHERE org_id = {org.id} AND domain = {domain} \
            AND verified_at IS NOT NULL"
    );
    match svc.app.db.maybe::<Record>(found).await? {
        Some(_) => Ok(()),
        None => Err(Error::forbidden(format!("This address is not at a domain of {}.", org.name))
            .code("sso_wrong_domain")),
    }
}

/// The first time: theirs is the account with that address, or a new one.
async fn newcomer(
    svc: &Svc,
    ctx: &Ctx,
    connection: &Connection,
    profile: &Profile,
    email: &str,
) -> Result<User> {
    let settings = svc.settings().await?;
    let method = format!("{SSO}{}", connection.name);
    let db = &svc.app.db;
    let known = User::by_email(db, email).await?;
    let name: String = profile.name.chars().filter(|c| !c.is_control()).take(200).collect();
    if known.is_none() {
        let about = json!({
            "email": email,
            "name": name,
            "user_metadata": {},
            "method": method,
            "ip": ctx.ip,
        });
        hooks::before_signup(settings.hooks.before_signup.as_deref(), about).await?;
    }
    let tx = db.begin().await?;
    let (id, over) = match known {
        Some(user) => {
            // nobody proved the address before: whoever made the account may be someone else
            let over = match users::claim(&tx, &user.id).await? {
                true => Some(sessions::end_all(&tx, &user.id).await?),
                false => None,
            };
            (user.id, over)
        }
        None => {
            let picture = profile.picture.as_deref().and_then(|p| users::avatar(p).ok()).flatten();
            let new = New {
                email: Some(email.into()),
                name,
                avatar_url: picture,
                verified: true,
                method: method.clone(),
                ..Default::default()
            };
            (users::create(&tx, &settings, new, None).await?.id, None)
        }
    };
    add_identity(&tx, &id, &connection.name, profile, Some(email)).await?;
    let entry = Entry {
        kind: "identity_linked",
        method: &method,
        user: Some(&id),
        email: Some(email),
        reason: None,
    };
    history::note(&tx, ctx, true, entry).await?;
    tx.commit().await?;
    if let Some(over) = over {
        svc.ended(over).await?;
    }
    svc.app.events.wake();
    User::by_id(db, &id).await?.ok_or_else(spent)
}

/// Makes them a member, or gives them the role their groups say. That is done each time, so the
/// organization's own directory decides. An owner stays one.
async fn place(
    svc: &Svc,
    connection: &Connection,
    org: &Details,
    user: &User,
    profile: &Profile,
) -> Result<()> {
    let settings = svc.settings().await?;
    let given = connection.role_for(&profile.claims);
    let role = given.unwrap_or(&connection.default_role);
    let about = json!({"connection": connection.name});
    if svc.join(&settings, org, user, role, about).await? {
        return Ok(());
    }
    let Some(role) = given else { return Ok(()) };
    let tx = svc.app.db.begin().await?;
    let changed = tx
        .run(sql!(
            "UPDATE auth.org_members SET role = {role} WHERE org_id = {org.id} \
                AND user_id = {user.id} AND role NOT IN ({role}, {OWNER})"
        ))
        .await?;
    if changed > 0 {
        let about = json!({"role": role, "connection": connection.name});
        note(&tx, org, user, "member_changed", Some(&user.id), about).await?;
    }
    tx.commit().await?;
    svc.app.events.wake();
    Ok(())
}
