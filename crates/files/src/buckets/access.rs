//! Whether a caller may do something with a file.
//!
//! A bucket's policy is asked in two ways that must agree. [`AccessCheck::may`] evaluates it in
//! memory for one file that is already known; [`AccessCheck::sql`] turns it into a condition, so
//! that a list leaves out what the caller may not see. Both start from the same context, taken
//! once per request, and both answer "no" when the policy cannot be decided.

use std::sync::Arc;

use deadpool_postgres::GenericClient;
use kernel::{
    App, Ctx, Error, Result,
    policy::{Cond, Fields, Params, Policies, Where},
};
use serde_json::Value;

use crate::buckets::model::{Action, Bucket};

/// What a policy sees of a file as `$record`: the names and types of its fields.
pub struct Record;

impl Fields for Record {
    fn type_of(&self, field: &str) -> Option<&str> {
        Some(match field {
            "name" | "bucket" | "folder" | "owner_id" | "content_type" => "text",
            "size" => "bigint",
            "created_at" => "timestamp with time zone",
            "metadata" => "jsonb",
            _ => return None,
        })
    }
}

/// Decides for one caller, with one idea of now. Made once for each request.
pub struct AccessCheck {
    about: Value,
    pub(crate) service: bool,
    signed_in: bool,
    pub(crate) policies: Arc<kernel::catalog::Catalog>,
}

impl AccessCheck {
    /// Takes down who is asking and which policies hold at this moment.
    pub fn new(app: &App, ctx: &Ctx) -> Self {
        Self {
            about: ctx.policy_context(),
            service: ctx.is_service(),
            signed_in: ctx.caller.is_some(),
            policies: app.catalog(),
        }
    }

    /// Whether a secret key is asking. Policies do not apply to one.
    pub fn service(&self) -> bool {
        self.service
    }

    /// The policy as a condition on the rows of `alias`.
    ///
    /// Values go into `params`, never into the text. A policy that cannot be decided gives
    /// [`Where::None`].
    pub fn sql(&self, bucket: &Bucket, action: Action, alias: &str, params: &mut Params) -> Where {
        if self.service || action == Action::Read && bucket.public {
            return Where::All;
        }
        let Some(cond) = bucket.cond(action) else {
            return Where::None;
        };
        cond.to_sql(&self.about, &self.policies.policies, &Record, alias, params)
            .unwrap_or_else(|error| {
                warn_undecided(bucket, &error);
                Where::None
            })
    }

    /// Refuses what no file at all would allow. Saying so gives nothing away about which files
    /// there are.
    pub fn ever(&self, bucket: &Bucket, action: Action) -> Result<()> {
        if self.sql(bucket, action, "o", &mut Params::default()) != Where::None {
            return Ok(());
        }
        Err(if self.signed_in {
            Error::forbidden("The bucket's policy does not allow this.")
        } else {
            Error::unauthorized("Sign in to do that.").code("not_signed_in")
        })
    }

    /// Whether the policy decides by any of these fields. Used to refuse an upload before its
    /// bytes are sent.
    pub fn looks_at(&self, bucket: &Bucket, action: Action, fields: &[&str]) -> bool {
        !self.service
            && bucket.cond(action).is_some_and(|c| {
                c.fields(&self.policies.policies)
                    .map_or(true, |f| f.iter().any(|f| fields.contains(&f.as_str())))
            })
    }

    /// Writing a file: a new one goes by `write`, one in the place of another by `update`.
    pub fn may_write(&self, bucket: &Bucket, new: &Value, old: Option<&Value>) -> bool {
        match old {
            None => self.may(bucket, Action::Write, new),
            Some(old) => {
                self.may(bucket, Action::Update, new) && self.may(bucket, Action::Update, old)
            }
        }
    }

    /// Refuses a caller who could neither add nor replace any file here.
    pub fn ever_write(&self, bucket: &Bucket) -> Result<()> {
        self.ever(bucket, Action::Write)
            .or_else(|refused| self.ever(bucket, Action::Update).map_err(|_| refused))
    }

    /// [`Self::looks_at`] for both policies an upload can meet.
    pub fn writing_looks_at(&self, bucket: &Bucket, fields: &[&str]) -> bool {
        self.looks_at(bucket, Action::Write, fields)
            || self.looks_at(bucket, Action::Update, fields)
    }

    /// Whether the policy allows this action on this one file.
    pub fn may(&self, bucket: &Bucket, action: Action, record: &Value) -> bool {
        if self.service || action == Action::Read && bucket.public {
            return true;
        }
        let Some(cond) = bucket.cond(action) else {
            return false;
        };
        let mut about = self.about.clone();
        about["record"] = record.clone();
        cond.evaluate(&about, &self.policies.policies)
            .unwrap_or_else(|error| {
                warn_undecided(bucket, &error);
                false
            })
    }
}

/// Notes a policy that could not be decided. The caller is only told "no": the reason is for
/// whoever
/// runs the project.
fn warn_undecided(bucket: &Bucket, error: &impl std::fmt::Display) {
    tracing::warn!(bucket = bucket.name, %error, "a bucket's policy could not be decided");
}

/// The parts of a bucket's policy, in the order of [`Action`](super::model::Action).
const POLICY_PARTS: [&str; 5] = ["read", "write", "delete", "list", "update"];

/// Reads a bucket's policies as they were sent, and refuses one that names what is not there, a
/// circle, or a field files do not have.
pub fn check_policies(policies: &[Option<Value>; 5], known: &Policies) -> Result<()> {
    for (part, policy) in POLICY_PARTS.iter().zip(policies) {
        let Some(policy) = policy else { continue };
        for field in Cond::read(policy)?.fields(known)? {
            if Record.type_of(&field).is_none() {
                return Err(Error::invalid(format!(
                    "The policy for \"{part}\" looks at \"{field}\", which a file \
                     does not have: name, bucket, folder, owner_id, size, \
                     content_type, created_at and metadata."
                ))
                .code("unknown_field"));
            }
        }
    }
    Ok(())
}

/// Writes down which policies a bucket uses, so that none of them is deleted.
pub async fn record_policy_uses(
    client: &impl GenericClient,
    bucket: &str,
    policies: &[Option<Value>; 5],
) -> Result<()> {
    let places = POLICY_PARTS.map(|part| format!("files:{bucket}.{part}"));
    client
        .execute(
            "DELETE FROM pb.policy_uses WHERE place = ANY($1)",
            &[&places.as_slice()],
        )
        .await?;
    for (place, policy) in places.iter().zip(policies) {
        let Some(policy) = policy else { continue };
        for name in Cond::read(policy)?.policies() {
            client
                .execute(
                    "INSERT INTO pb.policy_uses (place, policy) VALUES ($1, $2) ON \
                     CONFLICT DO NOTHING",
                    &[place, &name],
                )
                .await?;
        }
    }
    Ok(())
}
