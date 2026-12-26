//! Files: a bucket's list of them, one with all that is known about it, moving it, and links to it.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::{Answer, done};
use crate::client::Studio;
use crate::files::buckets::bucket;
use crate::request::{Asked, asked, encode, number, text};

/// A file's name as a part of an address. Its slashes stay: they are what makes folders.
pub fn key(key: &str) -> String {
    key.split('/').map(encode).collect::<Vec<_>>().join("/")
}

/// A page of a bucket's files, folder by folder.
pub async fn list(studio: &Studio, name: &str, query: &Asked) -> Result<Answer> {
    let mut path = format!(
        "/storage/v1/list/{}?limit={}",
        encode(name),
        number(query, "limit", 200, 1, 1000)
    );
    for part in ["prefix", "cursor"] {
        if let Some(v) = asked(query, part) {
            path += &format!("&{part}={}", encode(v));
        }
    }
    Ok(studio.get(&path).await?.into())
}

/// Deletes one file. Its name came as several parts of the address, one for each folder.
pub async fn remove(studio: &Studio, name: &str, rest: &[&str]) -> Result<Answer> {
    studio
        .ask(
            "DELETE",
            &format!(
                "/storage/v1/object/{}/{}",
                encode(name),
                rest.iter().map(|r| encode(r)).collect::<Vec<_>>().join("/")
            ),
            None,
        )
        .await?;
    done()
}

/// One file, by its whole name in `key`.
pub async fn one(studio: &Studio, name: &str, query: &Asked) -> Result<Answer> {
    Ok(
        object(studio, name, asked(query, "key").unwrap_or_default())
            .await?
            .into(),
    )
}

/// Gives a file another name, in the same bucket.
pub async fn rename(studio: &Studio, name: &str, body: Value) -> Result<Answer> {
    let (from, to) = (text(&body, "source"), text(&body, "target"));
    studio
        .ask(
            "POST",
            &format!("/storage/v1/move/{}/{}", encode(name), key(from)),
            Some(json!({"to": to})),
        )
        .await?;
    Ok(object(studio, name, to).await?.into())
}

/// The links to a bucket's files, or to one of them.
pub async fn shares(studio: &Studio, name: &str, query: &Asked) -> Result<Answer> {
    let which = asked(query, "key")
        .map(|k| format!("?key={}", encode(k)))
        .unwrap_or_default();
    Ok(json!({"data": studio.all(&bucket(name, &format!("/shares{which}"))).await?}).into())
}

/// Makes a link.
pub async fn share(studio: &Studio, name: &str, body: Value) -> Result<Answer> {
    Ok(studio
        .ask("POST", &bucket(name, "/shares"), Some(body))
        .await?
        .into())
}

/// Ends a link.
pub async fn unshare(studio: &Studio, name: &str, id: &str) -> Result<Answer> {
    studio
        .ask(
            "DELETE",
            &bucket(name, &format!("/shares/{}", encode(id))),
            None,
        )
        .await?;
    done()
}

/// Everything the page of a file shows: where it is, what it is, who sees it, and how a picture may be asked for in another size.
async fn object(studio: &Studio, name: &str, at: &str) -> Result<Value> {
    let row = studio
        .db()
        .await?
        .query_opt(
            "SELECT jsonb_build_object('key', o.name, 'name', \
             regexp_replace(o.name, '^.*/', ''), 'bucket', o.bucket, 'content_type', \
             o.content_type, 'size', o.size, 'created', extract(epoch FROM \
             o.created_at)::float8, 'modified', extract(epoch FROM o.updated_at)::float8, \
             'etag', o.etag,
        'owner_id', o.owner_id, 'metadata', o.metadata, 'visibility', CASE WHEN b.public \
             THEN 'public' ELSE 'policy' END, 'shares', (SELECT count(*) FROM files.shares h \
             WHERE h.bucket = o.bucket AND h.name = o.name AND h.revoked_at IS NULL AND \
             h.expires_at > now()))
        FROM files.objects o JOIN files.buckets b ON b.name = o.bucket WHERE o.bucket = \
             $1 AND o.name = $2",
            &[&name, &at],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such file."))?;
    let mut found: Value = row.get(0);
    let kind = text(&found, "content_type").to_owned();
    found["extension"] = text(&found, "name")
        .rsplit_once('.')
        .map(|(_, e)| format!(".{}", e.to_ascii_lowercase()))
        .unwrap_or_default()
        .into();
    found["url"] = format!(
        "{}/storage/v1/files/{}/{}",
        studio.url(),
        encode(name),
        key(at)
    )
    .into();
    found["transformable"] = [
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
        "image/bmp",
    ]
    .contains(&kind.as_str())
    .into();
    let mut limits = studio.get(&bucket(name, "")).await?["pictures"].take();
    limits["fits"] = json!(["contain", "cover", "fill"]);
    found["transforms"] = limits;
    found["provider"] = if studio.app.settings.storage.bucket.is_some() {
        "s3"
    } else {
        "local"
    }
    .into();
    Ok(found)
}
