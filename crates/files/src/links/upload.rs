//! Links for sending a file: the policy decides when the link is made, because the caller is
//! gone when the file comes.

use std::{sync::Arc, time::Duration};

use chrono::Utc;
use kernel::{Ctx, Error, Result};
use serde_json::{Value, json};

use crate::{
    buckets::{access::AccessCheck, model::Bucket},
    links::{COMPLETE, WRITE, grant::Grant, no_direct},
    objects::{
        model::{ChangedBy, Object},
        sniff,
    },
    routes::links::SignRequest,
    state::Files,
    store::Direct,
    uploads::rules::Upload,
};

impl Files {
    /// Makes a link for sending a file, after asking the policy about the largest file and the
    /// type it may be.
    ///
    /// With `direct` it makes two: one to the store for the bytes, and one to us that gives them
    /// their name.
    #[allow(clippy::too_many_arguments)]
    pub(crate) async fn sign_upload(
        self: &Arc<Self>,
        ctx: &Ctx,
        judge: &AccessCheck,
        bucket: &Bucket,
        name: &str,
        wish: SignRequest,
        until: i64,
        lasts: i64,
    ) -> Result<Value> {
        judge.ever_write(bucket)?;
        if wish.max_bytes.is_some_and(|m| m < 1) || wish.size.is_some_and(|s| s < 1) {
            return Err(Error::invalid("A size is a number of bytes above 0."));
        }
        if wish.size.or(wish.max_bytes).is_none() && judge.writing_looks_at(bucket, &["size"]) {
            return Err(Error::invalid(
                "The bucket's policy depends on the size of a file: say the \
                 largest in \"max_bytes\".",
            ));
        }
        let most = wish
            .size
            .or(wish.max_bytes)
            .unwrap_or(i64::MAX)
            .min(bucket.most());
        // the caller is not there any more when the file comes, so the policy decides now about
        // the largest file and the type it may be
        let content_type = match &wish.content_type {
            Some(given)
                if given.len() <= 127
                    && given.is_ascii()
                    && given.contains('/')
                    && !given.contains(char::is_control) =>
            {
                bucket.accepts(given, wish.size.unwrap_or(1))?;
                Some(given.clone())
            }
            Some(_) => {
                return Err(Error::invalid(
                    "\"content_type\" is not a type like image/png.",
                ));
            }
            None if judge.writing_looks_at(bucket, &["content_type"]) => {
                return Err(Error::invalid(
                    "The bucket's policy depends on the type of a file: say which \
                     in \"content_type\".",
                ));
            }
            None => None,
        };
        let old = self
            .find(&self.app.db().await?, &bucket.name, name, "")
            .await?;
        let owner = ctx.caller.as_ref().map(|c| c.id.clone());
        let now = Utc::now();
        let new = Object {
            bucket: bucket.name.clone(),
            name: name.into(),
            blob: String::new(),
            owner_id: old.as_ref().map_or(owner.clone(), |o| o.owner_id.clone()),
            size: most,
            content_type: content_type.clone().unwrap_or_default(),
            etag: String::new(),
            metadata: old
                .as_ref()
                .map_or_else(|| json!({}), |o| o.metadata.clone()),
            created_at: now,
            updated_at: now,
        };
        if !judge.may_write(
            bucket,
            &new.record(),
            old.as_ref().map(|o| o.record()).as_ref(),
        ) {
            return Err(Error::forbidden("The bucket's policy does not allow this."));
        }
        let mut grant = Grant {
            e: until,
            m: Some(most),
            t: content_type,
            o: owner,
            r: if judge.service() {
                Some("*".into())
            } else {
                old.map(|o| o.blob)
            },
            b: None,
        };
        if !wish.direct {
            let token = self.token(WRITE, &bucket.name, name, &grant);
            return Ok(json!({
                "url": self.link("signed", &bucket.name, name, &token),
                "expires_at": until,
                "method": WRITE,
            }));
        }
        let size = wish.size.ok_or_else(|| {
            Error::invalid("An upload straight to the store needs the \"size\" of the file.")
        })?;
        let kind = grant
            .t
            .clone()
            .unwrap_or_else(|| sniff::UNKNOWN_TYPE.into());
        bucket.accepts(&kind, size)?;
        // it stays loose until it is completed, and somewhat longer than anyone can write to it
        let mut arriving = self
            .arriving(Duration::from_secs(lasts as u64 + 600))
            .await?;
        let url = self
            .store
            .direct(
                &arriving.blob,
                Direct::Put {
                    size,
                    content_type: &kind,
                },
                Duration::from_secs(lasts as u64),
            )
            .ok_or_else(no_direct)?;
        arriving.leave();
        grant.b = Some(arriving.blob.clone());
        grant.t = Some(kind.clone());
        // a moment more, for a file whose last byte left in time
        grant.e = until + 300;
        let token = self.token(COMPLETE, &bucket.name, name, &grant);
        Ok(json!({
            "url": url,
            "expires_at": until,
            "method": WRITE,
            "headers": {"content-type": kind, "content-length": size.to_string()},
            "complete": self.link("complete", &bucket.name, name, &token),
        }))
    }

    /// The upload a link allows, as [`Upload`] says it.
    pub(crate) fn granted_upload<'a>(
        &self,
        grant: &Grant,
        bucket: &'a Bucket,
        name: &'a str,
        ctx: &Ctx,
    ) -> Upload<'a> {
        let (owner, replaces) = (grant.o.clone(), grant.r.clone());
        Upload {
            bucket,
            key: name,
            most: grant.m.unwrap_or(0).min(bucket.most()),
            only: grant.t.clone(),
            only_new: false,
            metadata: None,
            owner: grant.o.clone(),
            by: ChangedBy {
                actor: grant.o.clone(),
                depth: ctx.depth,
            },
            // someone else may have put a file there since the link was made; that one is not
            // the link's to replace
            allowed: Box::new(move |_, old| {
                old.is_none_or(|old| {
                    replaces
                        .as_deref()
                        .is_some_and(|r| r == "*" || r == old.blob)
                        || owner.is_some() && old.owner_id == owner
                })
            }),
        }
    }
}
