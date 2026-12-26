//! Links that do one thing with one file for a while: read it, or put it there. Whoever has one needs no key.
//!
//! What a link allows is in the link, signed and for anyone to read, so nobody's address is in it. The signature also covers the method, the bucket and the name, which are not in it: they are taken from the
//! request, so a link used for anything else is simply not signed.

use std::{sync::Arc, time::Duration};
use axum::{Json, body::Body, extract::{Path, Query, Request, State}, http::{HeaderMap, Method, StatusCode, header}, response::Response};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use chrono::Utc;
use hmac::{Hmac, Mac};
use kernel::{Ctx, Error, Open, Result, crypto::same};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::Sha256;
use crate::{Files, bucket::{Action, Bucket, Judge}, names, object::{At, By, Object, hidden, save}, serve::{Cache, How, disposition}, sniff, store::Direct, upload::{Arrived, Upload}};

type S = State<Arc<Files>>;
const LONGEST: i64 = 7 * 86_400;
/// A link to the store itself cannot be called back, so it is short.
const LONGEST_DIRECT: i64 = 3600;
const READ: &str = "GET";
const WRITE: &str = "PUT";
const COMPLETE: &str = "POST";

#[derive(Serialize, Deserialize, Default)]
struct Grant {
    /// Until when, in unix seconds.
    e: i64,
    /// The most bytes, for an upload. Exactly how many, for one straight to the store.
    #[serde(default, skip_serializing_if = "Option::is_none")] m: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")] t: Option<String>,
    /// Whose file it will be.
    #[serde(default, skip_serializing_if = "Option::is_none")] o: Option<String>,
    /// The file it may replace: the one that was there when the link was made. `*` is any.
    #[serde(default, skip_serializing_if = "Option::is_none")] r: Option<String>,
    /// Where the bytes went, when they went straight to the store.
    #[serde(default, skip_serializing_if = "Option::is_none")] b: Option<String>,
}
pub fn key(secret: &str) -> [u8; 32] { let mut mac = Hmac::<Sha256>::new_from_slice(secret.as_bytes()).expect("any length is a key"); mac.update(b"pawabase files: links v1"); mac.finalize().into_bytes().into() }
impl Files {
    fn signature(&self, method: &str, bucket: &str, name: &str, grant: &str) -> String {
        let mut mac = Hmac::<Sha256>::new_from_slice(&self.link_key).expect("any length is a key");
        // none of these can have a line break in it
        mac.update(format!("v1\n{method}\n{bucket}\n{name}\n{grant}").as_bytes());
        URL_SAFE_NO_PAD.encode(mac.finalize().into_bytes())
    }
    fn token(&self, method: &str, bucket: &str, name: &str, grant: &Grant) -> String {
        let grant = URL_SAFE_NO_PAD.encode(serde_json::to_vec(grant).unwrap_or_default());
        let signature = self.signature(method, bucket, name, &grant);
        format!("{grant}.{signature}")
    }
    fn granted(&self, method: &str, bucket: &str, name: &str, token: &str) -> Result<Grant> {
        let wrong = || Error::forbidden("This link does not allow that.").code("link_invalid");
        names::file(name)?;
        let (grant, signature) = token.split_once('.').ok_or_else(wrong)?;
        if !same(&self.signature(method, bucket, name, grant), signature) { return Err(wrong()); }
        let grant: Grant = serde_json::from_slice(&URL_SAFE_NO_PAD.decode(grant).map_err(|_| wrong())?).map_err(|_| wrong())?;
        if grant.e <= Utc::now().timestamp() { return Err(Error::forbidden("This link has expired.").code("link_expired")); }
        Ok(grant)
    }
    fn link(&self, what: &str, bucket: &str, name: &str, token: &str) -> String { format!("{}/storage/v1/{what}/{bucket}/{}?token={token}", self.app.settings.public_url, names::encode(name)) }
}

/// `direct` gives an address at the S3 store itself, so that a large file does not pass through here.
#[derive(Deserialize)] #[serde(deny_unknown_fields)]
pub struct Wish { #[serde(default = "read")] method: String, expires_in: Option<i64>, content_type: Option<String>, max_bytes: Option<i64>, #[serde(default)] direct: bool, size: Option<i64>, download: Option<String> }
fn read() -> String { READ.into() }
pub async fn sign(State(files): S, ctx: Ctx, Path((bucket, name)): At, Json(wish): Json<Wish>) -> Result<Json<Value>> {
    names::file(&name)?;
    let lasts = wish.expires_in.unwrap_or(300);
    if !(1..=LONGEST).contains(&lasts) { return Err(Error::invalid("A link works for a second to 7 days.")); }
    if wish.direct && lasts > LONGEST_DIRECT { return Err(Error::invalid("A link straight to the store works for an hour at most.")); }
    let bucket = files.bucket(&bucket).await?;
    let judge = Judge::new(&files.app, &ctx);
    let until = Utc::now().timestamp() + lasts;
    match wish.method.to_ascii_uppercase().as_str() {
        READ => {
            let object = files.seen(&judge, &bucket, &name, Action::Read).await?;
            let url = if wish.direct {
                let what = Direct::Get { content_type: &object.content_type, disposition: &disposition(&object.content_type, &object.name, wish.download.as_deref()) };
                files.store.direct(&object.blob, what, Duration::from_secs(lasts as u64)).ok_or_else(no_direct)?
            } else { files.link("signed", &bucket.name, &name, &files.token(READ, &bucket.name, &name, &Grant { e: until, ..Grant::default() })) };
            Ok(Json(json!({"url": url, "expires_at": until, "method": READ})))
        }
        WRITE => files.sign_upload(&ctx, &judge, &bucket, &name, wish, until, lasts).await.map(Json),
        _ => Err(Error::invalid("A link is for GET or PUT.")),
    }
}
fn no_direct() -> Error { Error::invalid("This project keeps its files itself: there is no store to link to directly. Leave out \"direct\".").code("no_direct_links") }

impl Files {
    #[allow(clippy::too_many_arguments)]
    async fn sign_upload(self: &Arc<Self>, ctx: &Ctx, judge: &Judge, bucket: &Bucket, name: &str, wish: Wish, until: i64, lasts: i64) -> Result<Value> {
        judge.ever(bucket, Action::Write)?;
        if wish.max_bytes.is_some_and(|m| m < 1) || wish.size.is_some_and(|s| s < 1) { return Err(Error::invalid("A size is a number of bytes above 0.")); }
        if wish.size.or(wish.max_bytes).is_none() && judge.looks_at(bucket, Action::Write, &["size"]) { return Err(Error::invalid("The bucket's policy depends on the size of a file: say the largest in \"max_bytes\".")); }
        let most = wish.size.or(wish.max_bytes).unwrap_or(i64::MAX).min(bucket.most());
        // the caller is not there any more when the file comes, so the policy decides now about the largest file and the type it may be
        let content_type = match &wish.content_type {
            Some(given) if given.len() <= 127 && given.is_ascii() && given.contains('/') && !given.contains(char::is_control) => { bucket.accepts(given, wish.size.unwrap_or(1))?; Some(given.clone()) }
            Some(_) => return Err(Error::invalid("\"content_type\" is not a type like image/png.")),
            None if judge.looks_at(bucket, Action::Write, &["content_type"]) => return Err(Error::invalid("The bucket's policy depends on the type of a file: say which in \"content_type\".")),
            None => None,
        };
        let old = self.find(&self.app.db().await?, &bucket.name, name, "").await?;
        let owner = ctx.caller.as_ref().map(|c| c.id.clone());
        let now = Utc::now();
        let new = Object { bucket: bucket.name.clone(), name: name.into(), blob: String::new(), owner_id: old.as_ref().map_or(owner.clone(), |o| o.owner_id.clone()), size: most, content_type: content_type.clone().unwrap_or_default(), etag: String::new(), metadata: old.as_ref().map_or_else(|| json!({}), |o| o.metadata.clone()), created_at: now, updated_at: now };
        if !judge.may(bucket, Action::Write, &new.record()) || old.as_ref().is_some_and(|o| !judge.may(bucket, Action::Write, &o.record())) { return Err(Error::forbidden("The bucket's policy does not allow this.")); }
        let mut grant = Grant { e: until, m: Some(most), t: content_type, o: owner, r: if judge.service() { Some("*".into()) } else { old.map(|o| o.blob) }, b: None };
        if !wish.direct { return Ok(json!({"url": self.link("signed", &bucket.name, name, &self.token(WRITE, &bucket.name, name, &grant)), "expires_at": until, "method": WRITE})); }
        let size = wish.size.ok_or_else(|| Error::invalid("An upload straight to the store needs the \"size\" of the file."))?;
        let kind = grant.t.clone().unwrap_or_else(|| sniff::UNKNOWN.into());
        bucket.accepts(&kind, size)?;
        // it stays loose until it is completed, and somewhat longer than anyone can write to it
        let mut arriving = self.arriving(Duration::from_secs(lasts as u64 + 600)).await?;
        let url = self.store.direct(&arriving.blob, Direct::Put { size, content_type: &kind }, Duration::from_secs(lasts as u64)).ok_or_else(no_direct)?;
        arriving.leave();
        grant.b = Some(arriving.blob.clone());
        grant.t = Some(kind.clone());
        // a moment more, for a file whose last byte left in time
        grant.e = until + 300;
        Ok(json!({"url": url, "expires_at": until, "method": WRITE, "headers": {"content-type": kind, "content-length": size.to_string()}, "complete": self.link("complete", &bucket.name, name, &self.token(COMPLETE, &bucket.name, name, &grant))}))
    }
    fn granted_upload<'a>(&self, grant: &Grant, bucket: &'a Bucket, name: &'a str, ctx: &Ctx) -> Upload<'a> {
        let (owner, replaces) = (grant.o.clone(), grant.r.clone());
        Upload { bucket, key: name, most: grant.m.unwrap_or(0).min(bucket.most()), only: grant.t.clone(), only_new: false, metadata: None, owner: grant.o.clone(), by: By { actor: grant.o.clone(), depth: ctx.depth },
            // someone else may have put a file there since the link was made; that one is not the link's to replace
            allowed: Box::new(move |_, old| old.is_none_or(|old| replaces.as_deref().is_some_and(|r| r == "*" || r == old.blob) || owner.is_some() && old.owner_id == owner)) }
    }
}
#[derive(Deserialize)] pub struct Token { #[serde(default)] token: String, download: Option<String> }
pub async fn open(State(files): S, Path((bucket, name)): At, Query(asked): Query<Token>, method: Method, headers: HeaderMap) -> Result<Response> {
    files.granted(READ, &bucket, &name, &asked.token)?;
    let object = files.find(&files.app.db().await?, &bucket, &name, "").await?.ok_or_else(hidden)?;
    files.serve(&object, How { head: method == Method::HEAD, save: save(asked.download), cache: Cache::Private(0) }, &headers).await
}
pub async fn put(State(files): S, ctx: Open, Path((bucket, name)): At, Query(asked): Query<Token>, request: Request<Body>) -> Result<(StatusCode, Json<Value>)> {
    let grant = files.granted(WRITE, &bucket, &name, &asked.token)?;
    let bucket = files.bucket(&bucket).await?;
    let upload = files.granted_upload(&grant, &bucket, &name, &ctx);
    upload.check(&files, None).await?;
    // what the link says it is, unless the sender says otherwise: then it is told
    let mut request = request;
    if !request.headers().contains_key(header::CONTENT_TYPE) && let Some(kind) = grant.t.as_deref().and_then(|t| t.parse().ok()) { request.headers_mut().insert(header::CONTENT_TYPE, kind); }
    Ok((StatusCode::CREATED, Json(files.take(upload, request).await?.stored(&files))))
}
/// The file went straight to the store: looks at what is there, and gives it its name.
pub async fn complete(State(files): S, ctx: Open, Path((bucket, name)): At, Query(asked): Query<Token>) -> Result<(StatusCode, Json<Value>)> {
    let grant = files.granted(COMPLETE, &bucket, &name, &asked.token)?;
    let bucket = files.bucket(&bucket).await?;
    let (Some(sent), Some(size)) = (&grant.b, grant.m) else { return Err(Error::invalid("This link has no upload to complete.")) };
    let upload = files.granted_upload(&grant, &bucket, &name, &ctx);
    upload.check(&files, None).await?;
    let missing = || Error::conflict("The file is not in the store yet. Send it to the first address, then come back.").code("not_uploaded");
    if files.app.db().await?.query_opt("SELECT FROM files.loose WHERE blob = $1", &[sent]).await?.is_none() { return Err(missing()); }
    // whoever has the first address can still write there: the file is what is in this copy, which only we can write
    let mut arriving = files.arriving(Duration::from_secs(3600)).await?;
    if !files.store.copy(sent, &arriving.blob).await? { return Err(missing()); }
    if files.store.size(&arriving.blob).await? != Some(size as u64) { return Err(Error::invalid("The file in the store does not have the size it was announced with.").code("wrong_size")); }
    let mut head = Vec::new();
    let mut bytes = files.store.get(&arriving.blob, 0, (size as u64).min(sniff::HEAD as u64) - 1).await?.ok_or_else(missing)?;
    while let Some(part) = futures::StreamExt::next(&mut bytes).await { head.extend_from_slice(&part.map_err(Error::internal)?); }
    let content_type = sniff::settle(grant.t.as_deref().unwrap_or_default(), &head);
    bucket.accepts(&content_type, size)?;
    upload.typed(&content_type)?;
    let arrived = Arrived { etag: kernel::crypto::sha256(&arriving.blob)[..32].to_owned(), blob: arriving.blob.clone(), size, content_type };
    let object = files.settle(&upload, &mut arriving, &arrived).await?;
    Ok((StatusCode::CREATED, Json(object.stored(&files))))
}
