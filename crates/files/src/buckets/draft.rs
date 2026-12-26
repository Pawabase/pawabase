//! A bucket being made or changed: each field is checked as it is read, and all of it is saved
//! in one transaction.

use axum::Json;
use kernel::{Admin, Error, Result, app::audit};
use serde_json::{Map, Value, json};

use crate::{
    buckets::{
        access::{check_policies, record_policy_uses},
        model::{Bucket, COLUMNS, LARGEST_MAX_SIZE},
        pictures::PictureLimits,
    },
    state::Files,
};

/// What a bucket says about itself. A change names only what changes; `null` goes back to the
/// usual.
#[derive(Default)]
pub(crate) struct BucketDraft {
    pub(crate) public: bool,
    pub(crate) policies: [Option<Value>; 5],
    pub(crate) pictures: PictureLimits,
    pub(crate) max_size: Option<i64>,
    pub(crate) types: Vec<String>,
    pub(crate) cache_seconds: i32,
    pub(crate) description: String,
}

impl BucketDraft {
    /// A draft that starts as the bucket is now.
    pub(crate) fn of(bucket: &Bucket) -> Self {
        Self {
            public: bucket.public,
            policies: bucket.policies.clone(),
            pictures: bucket.pictures.clone(),
            max_size: bucket.max_size,
            types: bucket.types.clone(),
            cache_seconds: bucket.cache_seconds,
            description: bucket.description.clone(),
        }
    }

    /// Takes over the fields that were sent. An unknown field is an error, so that a typing
    /// mistake does not pass for a setting.
    pub(crate) fn apply(&mut self, given: Map<String, Value>) -> Result<()> {
        let wrong = |what: &str| Error::invalid(what.to_owned());
        for (name, value) in given {
            match name.as_str() {
                "name" => {}
                "public" => {
                    self.public = value
                        .as_bool()
                        .ok_or_else(|| wrong("\"public\" is true or false."))?
                }
                "max_size" if value.is_null() => self.max_size = None,
                "max_size" => {
                    self.max_size = Some(
                        value
                            .as_i64()
                            .filter(|n| (1..=LARGEST_MAX_SIZE).contains(n))
                            .ok_or_else(|| {
                                wrong("\"max_size\" is a number of bytes, up to 5 GB.")
                            })?,
                    )
                }
                "cache_seconds" => {
                    self.cache_seconds = value
                        .as_i64()
                        .filter(|n| (0..=31_536_000).contains(n))
                        .ok_or_else(|| wrong("\"cache_seconds\" goes from 0 to a year."))?
                        as i32
                }
                "pictures" => {
                    self.pictures = serde_json::from_value(value)
                        .map_err(|e| wrong(&format!("\"pictures\" cannot be read: {e}.")))?;
                    self.pictures.check()?;
                }
                "description" => {
                    self.description = value
                        .as_str()
                        .filter(|d| d.len() <= 500)
                        .ok_or_else(|| wrong("\"description\" is a text of 500 letters at most."))?
                        .into()
                }
                "types" => {
                    let types: Vec<String> = serde_json::from_value(value).map_err(|_| {
                        wrong("\"types\" is a list like [\"image/*\", \"application/pdf\"].")
                    })?;
                    if types.len() > 100 {
                        return Err(wrong("A bucket names 100 types at most."));
                    }
                    self.types = types
                        .iter()
                        .map(|t| t.trim().to_ascii_lowercase())
                        .collect();
                    let fits = |t: &String| {
                        t.len() <= 127
                            && t.split_once('/').is_some_and(|(a, b)| {
                                !a.is_empty()
                                    && (b == "*"
                                        || !b.is_empty() && !b.contains(['/', '*', ';', ' ']))
                                    && (!a.contains('*') || t == "*/*")
                            })
                    };
                    if let Some(bad) = self.types.iter().find(|t| !fits(t)) {
                        return Err(wrong(&format!(
                            "\"{bad}\" is not a type like image/png or image/*."
                        )));
                    }
                }
                "policies" => {
                    let Value::Object(policies) = value else {
                        return Err(wrong("\"policies\" has read, write, delete and list."));
                    };
                    for (part, policy) in policies {
                        let i = ["read", "write", "delete", "list", "update"]
                            .iter()
                            .position(|p| *p == part)
                            .ok_or_else(|| {
                                wrong(&format!(
                                    "There is no policy for \"{part}\": there is read, write, \
                                     update, delete and list."
                                ))
                            })?;
                        self.policies[i] = Some(policy).filter(|p| !p.is_null());
                    }
                }
                other => return Err(wrong(&format!("A bucket has no \"{other}\"."))),
            }
        }
        Ok(())
    }
}

impl Files {
    /// Writes the draft down as a `new` bucket or over the old one, with the policies it uses
    /// and an entry in the audit log.
    pub(crate) async fn save(
        &self,
        admin: &Admin,
        name: &str,
        draft: BucketDraft,
        new: bool,
    ) -> Result<Json<Value>> {
        check_policies(&draft.policies, &self.app.catalog().policies)?;
        let mut client = self.app.db().await?;
        let tx = client.transaction().await?;
        let [read, write, delete, list, update] = &draft.policies;
        let sql = if new {
            "INSERT INTO files.buckets (name, \
             public, \"read\", \"write\", \"delete\", list, max_size, types, \
             cache_seconds, description, \"update\", pictures) VALUES ($1, \
             $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12) ON CONFLICT DO NOTHING"
        } else {
            "UPDATE files.buckets SET public = $2, \"read\" = $3, \"write\" \
             = $4, \"delete\" = $5, list = $6, max_size = $7, types = $8, \
             cache_seconds = $9, description = $10, \"update\" = $11, \
             pictures = $12, updated_at = now() WHERE name = $1"
        };
        let row = tx
            .query_opt(
                &format!("{sql} RETURNING {COLUMNS}"),
                &[
                    &name,
                    &draft.public,
                    read,
                    write,
                    delete,
                    list,
                    &draft.max_size,
                    &draft.types,
                    &draft.cache_seconds,
                    &draft.description,
                    update,
                    &json!(draft.pictures),
                ],
            )
            .await?;
        let Some(row) = row else {
            return Err(if new {
                Error::conflict(format!("There is a bucket called \"{name}\" already."))
                    .code("already_exists")
            } else {
                Error::not_found("There is no such bucket.")
            });
        };
        record_policy_uses(&tx, name, &draft.policies).await?;
        let bucket = Bucket::from(&row).manage();
        audit(
            &tx,
            admin,
            if new {
                "files.bucket.created"
            } else {
                "files.bucket.changed"
            },
            name,
            json!({"public": draft.public, "policies": bucket["policies"]}),
        )
        .await?;
        tx.commit().await?;
        drop(client);
        self.read_buckets().await?;
        Ok(Json(bucket))
    }
}
