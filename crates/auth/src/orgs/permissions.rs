//! What a role can allow: some things about the organization itself (`org:…`), and the app's own,
//! named in the project's settings.

use std::collections::BTreeSet;

use kernel::Result;

use super::roles::{OWNER, role_key, word};
use crate::{
    config::{OrgPermission, Orgs},
    service::unprocessable,
};

/// What can be allowed about the organization itself, with words for Studio.
pub const SYSTEM: [(&str, &str); 7] = [
    (
        "org:update",
        "Rename the organization and change its details",
    ),
    ("org:delete", "Delete the organization"),
    (
        "org:members.invite",
        "Invite people and take invitations back",
    ),
    (
        "org:members.manage",
        "Change members' roles and remove members",
    ),
    (
        "org:roles.manage",
        "Make and change the organization's own roles",
    ),
    ("org:teams.manage", "Make teams and choose who is in them"),
    ("org:security.manage", "Change how members must sign in"),
];

/// Reading what happened is its own permission, listed after the ones that change something.
pub const AUDIT: (&str, &str) = ("org:audit.read", "Read what happened in the organization");

/// Every permission there is in this project, with a description.
pub fn catalog(orgs: &Orgs) -> Vec<(String, String)> {
    SYSTEM
        .iter()
        .chain([&AUDIT])
        .map(|(k, d)| ((*k).to_owned(), (*d).to_owned()))
        .chain(
            orgs.permissions
                .iter()
                .map(|p| (p.key.clone(), p.description.clone())),
        )
        .collect()
}

/// What permissions stand for now: `invoices.*` is every one that starts so, and ones the project
/// no longer has are left out.
pub fn expand(orgs: &Orgs, granted: &[String]) -> BTreeSet<String> {
    let known = catalog(orgs);
    let mut all = BTreeSet::new();
    for one in granted {
        if one == "*" {
            all.insert(one.clone());
        } else if let Some(start) = one.strip_suffix('*').filter(|s| s.ends_with(['.', ':'])) {
            all.extend(
                known
                    .iter()
                    .filter(|(k, _)| k.starts_with(start))
                    .map(|(k, _)| k.clone()),
            );
        } else if known.iter().any(|(k, _)| k == one) {
            all.insert(one.clone());
        }
    }
    all
}

/// Refuses permissions the project does not have, and gives back the rest sorted and without
/// doubles.
pub fn check_permissions(orgs: &Orgs, permissions: &[String]) -> Result<Vec<String>> {
    if permissions.len() > 200 {
        return Err(unprocessable("A role has at most 200 permissions."));
    }
    let known = catalog(orgs);
    for one in permissions {
        let there = match one.strip_suffix('*') {
            Some(start) => {
                start.ends_with(['.', ':']) && known.iter().any(|(k, _)| k.starts_with(start))
            }
            None => known.iter().any(|(k, _)| k == one),
        };
        if !there {
            return Err(unprocessable(format!(
                "\"{one}\" is not one of this project's permissions."
            )));
        }
    }
    Ok(permissions
        .iter()
        .cloned()
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect())
}

/// What the project's settings say about organizations.
pub fn check_settings(orgs: &Orgs) -> Result<()> {
    if orgs.roles.len() > 50 || orgs.permissions.len() > 500 {
        return Err(unprocessable("orgs: at most 50 roles and 500 permissions."));
    }
    for OrgPermission { key, .. } in &orgs.permissions {
        if key.starts_with("org:") || !key.split('.').all(word) {
            return Err(unprocessable(format!(
                "orgs.permissions: \"{key}\" is not a permission's name, like invoices.write."
            )));
        }
    }
    for role in &orgs.roles {
        role_key(&role.key)?;
        if role.key == OWNER {
            return Err(unprocessable(
                "orgs.roles: an owner may do everything; that cannot change.",
            ));
        }
        check_permissions(orgs, &role.permissions)?;
    }
    Ok(())
}
