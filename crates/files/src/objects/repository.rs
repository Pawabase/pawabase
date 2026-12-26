//! Finding, placing and removing the rows of files.
//!
//! Everything that changes a row takes the caller's transaction and writes its event in it, so a
//! change and the word about it happen together or not at all.

use deadpool_postgres::GenericClient;
use kernel::{Result, events::Events};
use serde_json::json;

use crate::{
    buckets::{
        access::AccessCheck,
        model::{Action, Bucket},
    },
    objects::{
        model::{COLUMNS, ChangedBy, Object, file_not_found},
        names,
    },
    state::Files,
};

impl Files {
    /// The address of a file on this project.
    pub fn url(&self, bucket: &str, name: &str) -> String {
        format!(
            "{}/storage/v1/files/{bucket}/{}",
            self.app.settings.public_url,
            names::encode_path(name)
        )
    }

    /// A file by name, whoever asks. `lock` is added to the query, such as `FOR UPDATE` in a
    /// transaction that will change it.
    pub async fn find(
        &self,
        client: &impl GenericClient,
        bucket: &str,
        name: &str,
        lock: &str,
    ) -> Result<Option<Object>> {
        Ok(client
            .query_opt(
                &client
                    .prepare_cached(&format!(
                        "SELECT {COLUMNS} FROM files.objects o WHERE o.bucket = $1 AND \
                         o.name = $2 {lock}"
                    ))
                    .await?,
                &[&bucket, &name],
            )
            .await?
            .as_ref()
            .map(Object::from))
    }

    /// A file this caller may do something with. One they may not is as good as missing: its
    /// name is not given away.
    pub async fn seen(
        &self,
        judge: &AccessCheck,
        bucket: &Bucket,
        name: &str,
        action: Action,
    ) -> Result<Object> {
        names::check_file_name(name)?;
        judge.ever(bucket, action)?;
        self.find(&self.app.db().await?, &bucket.name, name, "")
            .await?
            .filter(|o| judge.may(bucket, action, &o.record()))
            .ok_or_else(file_not_found)
    }

    /// One change at a time to each of these names, also while there is no file yet and so no
    /// row to lock.
    ///
    /// Taken in one order by everyone, so that nobody waits in a circle.
    pub async fn lock(
        &self,
        client: &impl GenericClient,
        places: &mut [(&str, &str)],
    ) -> Result<()> {
        places.sort_unstable();
        for (bucket, name) in places {
            client
                .execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1, 7))",
                    &[&format!("{bucket}/{name}")],
                )
                .await?;
        }
        Ok(())
    }

    /// Puts a file in its place, over the one that was there. The name is locked, and both were
    /// allowed.
    ///
    /// The old one's bytes are let go, and `file.created` is written in the same transaction.
    pub async fn place(
        &self,
        client: &impl GenericClient,
        new: &Object,
        old: Option<&Object>,
        by: &ChangedBy,
    ) -> Result<Object> {
        let sql = "INSERT INTO files.objects AS o (bucket, name, blob, owner_id, \
            size, content_type, etag, metadata) VALUES ($1, $2, $3, $4, $5, \
            $6, $7, $8)
            ON CONFLICT (bucket, name) DO UPDATE SET blob = \
            excluded.blob, owner_id = excluded.owner_id, size = \
            excluded.size, content_type = excluded.content_type, etag = \
            excluded.etag, metadata = excluded.metadata, updated_at = now()";
        let row = client
            .query_one(
                &format!("{sql} RETURNING {COLUMNS}"),
                &[
                    &new.bucket,
                    &new.name,
                    &new.blob,
                    &new.owner_id,
                    &new.size,
                    &new.content_type,
                    &new.etag,
                    &new.metadata,
                ],
            )
            .await?;
        if let Some(old) = old {
            self.let_go(client, &old.blob).await?;
        }
        let placed = Object::from(&row);
        let mut event = placed.event();
        event["replaced"] = json!(old.is_some());
        Events::emit(
            client,
            "file.created",
            &event,
            by.actor.as_deref(),
            by.depth,
        )
        .await?;
        Ok(placed)
    }

    /// Its bytes go once nobody can still be reading them, unless another file has them too.
    pub async fn let_go(&self, client: &impl GenericClient, blob: &str) -> Result<()> {
        client
            .execute(
                "INSERT INTO files.loose (blob, arriving, due) VALUES ($1, \
                 false, now() + make_interval(secs => $2)) ON CONFLICT (blob) DO \
                 UPDATE SET arriving = false, due = excluded.due",
                &[&blob, &self.limits.linger.as_secs_f64()],
            )
            .await?;
        Ok(())
    }

    /// Takes the row away and writes `file.deleted`. What happens to its bytes is up to the
    /// caller: moving a file keeps them.
    pub(crate) async fn remove(
        &self,
        client: &impl GenericClient,
        object: &Object,
        by: &ChangedBy,
    ) -> Result<()> {
        client
            .execute(
                "DELETE FROM files.objects WHERE bucket = $1 AND name = $2",
                &[&object.bucket, &object.name],
            )
            .await?;
        Events::emit(
            client,
            "file.deleted",
            &object.event(),
            by.actor.as_deref(),
            by.depth,
        )
        .await?;
        Ok(())
    }
}
