//! Folders. There are none in storage: one is there because files have its name in front of theirs.

use axum::body::Body;
use axum::http::{HeaderMap, Method, header};
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::Answer;
use crate::client::Studio;
use crate::files::key;
use crate::request::{Asked, asked, encode, text};

/// Makes an empty folder: a file `.keep` in it, until something else is.
// a folder is there because of the files in it: an empty one is kept as a note, until something is in it
pub async fn create(studio: &Studio, name: &str, body: Value) -> Result<Answer> {
    let prefix = text(&body, "prefix").trim_matches('/');
    if prefix.is_empty() || prefix.len() > 500 || prefix.contains("//") {
        return Err(Error::invalid("Give the folder a name."));
    }
    studio
        .send(
            Method::PUT,
            &format!("/storage/v1/object/{}/{}/.keep", encode(name), key(prefix)),
            HeaderMap::from_iter([(
                header::CONTENT_TYPE,
                "application/octet-stream"
                    .parse()
                    .map_err(Error::internal)?,
            )]),
            Body::empty(),
        )
        .await?;
    Ok(json!({"prefix": format!("{prefix}/")}).into())
}

/// Deletes a folder with everything below it, file by file, so that each leaves the way one by itself does.
pub async fn remove(studio: &Studio, name: &str, query: &Asked, body: Value) -> Result<Answer> {
    let prefix = asked(query, "prefix")
        .map(str::to_owned)
        .unwrap_or_else(|| text(&body, "prefix").to_owned());
    let prefix = format!("{}/", prefix.trim_matches('/'));
    if prefix == "/" {
        return Err(Error::invalid("Say which folder."));
    }
    let mut gone = 0;
    loop {
        let found = studio
            .db()
            .await?
            .query(
                "SELECT name FROM files.objects WHERE bucket = $1 AND \
             starts_with(name, $2) ORDER BY name LIMIT 500",
                &[&name, &prefix],
            )
            .await?;
        if found.is_empty() {
            break;
        }
        for row in &found {
            studio
                .ask(
                    "DELETE",
                    &format!("/storage/v1/object/{}/{}", encode(name), key(row.get(0))),
                    None,
                )
                .await?;
        }
        gone += found.len();
    }
    Ok(json!({"deleted": gone}).into())
}
