//! Moving and copying: the row gets another name or a twin, and the bytes stay where they are.

use axum::Json;
use kernel::{Ctx, Error, Result};
use serde::Deserialize;
use serde_json::Value;

use crate::{
    buckets::{access::AccessCheck, model::Action},
    objects::{
        model::{ChangedBy, Object, file_not_found},
        names,
    },
    state::Files,
};

/// Where a file goes. Without `overwrite`, a file that is there already is left alone and the
/// request refused.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TransferRequest {
    pub(crate) to: String,
    pub(crate) bucket: Option<String>,
    #[serde(default)]
    overwrite: bool,
}

impl Files {
    /// Moves or copies, `away` being whether the old name goes.
    ///
    /// Both names are locked first, in one order, so that two transfers in opposite directions
    /// cannot wait for each other. The caller needs to read the source, delete it when it moves,
    /// and write to the target.
    pub(crate) async fn transfer(
        &self,
        ctx: &Ctx,
        from: &str,
        key: &str,
        target: TransferRequest,
        away: bool,
    ) -> Result<Json<Value>> {
        names::check_file_name(key)?;
        names::check_file_name(&target.to)?;
        let (from, to) = (
            self.bucket(from).await?,
            self.bucket(target.bucket.as_deref().unwrap_or(from))
                .await?,
        );
        if from.name == to.name && key == target.to {
            return Err(Error::invalid("The file is there already."));
        }
        let judge = AccessCheck::new(&self.app, ctx);
        judge.ever(&from, Action::Read)?;
        if away {
            judge.ever(&from, Action::Delete)?;
        }
        judge.ever_write(&to)?;
        let refused = || Error::forbidden("The bucket's policy does not allow this.");
        let mut client = self.app.db().await?;
        let tx = client.transaction().await?;
        self.lock(&tx, &mut [(&from.name, key), (&to.name, &target.to)])
            .await?;
        let source = self
            .find(&tx, &from.name, key, "FOR UPDATE")
            .await?
            .filter(|o| judge.may(&from, Action::Read, &o.record()))
            .ok_or_else(file_not_found)?;
        if away && !judge.may(&from, Action::Delete, &source.record()) {
            return Err(refused());
        }
        let owner_id = if away {
            source.owner_id.clone()
        } else {
            ctx.caller.as_ref().map(|c| c.id.clone())
        };
        let old = self.find(&tx, &to.name, &target.to, "FOR UPDATE").await?;
        let new = Object {
            bucket: to.name.clone(),
            name: target.to,
            owner_id,
            created_at: chrono::Utc::now(),
            ..source.clone()
        };
        if !judge.may_write(
            &to,
            &new.record(),
            old.as_ref().map(|o| o.record()).as_ref(),
        ) {
            return Err(refused());
        }
        if old.is_some() && !target.overwrite {
            return Err(
                Error::conflict("There is a file with that name already.").code("already_exists")
            );
        }
        to.accepts(&new.content_type, new.size)?;
        if away {
            self.remove(&tx, &source, &ChangedBy::of(ctx)).await?;
        }
        let placed = self
            .place(&tx, &new, old.as_ref(), &ChangedBy::of(ctx))
            .await?;
        tx.commit().await?;
        self.app.events.wake();
        Ok(Json(placed.stored(self)))
    }
}
