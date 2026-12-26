//! Buckets and the files in them.

use std::sync::Arc;
use axum::{body::Body, extract::{Path, RawQuery, State}, http::{HeaderMap, Method, header}, response::{IntoResponse, Response}};
use kernel::{Admin, App, Error, Result};
use serde_json::{Map, Value, json};
use crate::{Answer, Asked, S, asked, done, encode, nothing, text};

const BUCKETS: &str = "/storage/v1/manage/buckets";
const POLICIES: [(&str, &str); 5] = [("read_policy", "read"), ("write_policy", "write"), ("update_policy", "update"), ("delete_policy", "delete"), ("list_policy", "list")];

fn shown(b: &Value) -> Value {
    let mut out = json!({"id": b["name"], "name": b["name"], "description": b["description"], "public": b["public"], "accepts": b["types"], "max_bytes": b["max_size"].as_i64().unwrap_or(0), "signed_uploads": true, "signed_downloads": false,
        "transforms": b["pictures"], "cache_max_age": b["cache_seconds"], "created_at": b["created_at"], "updated_at": b["updated_at"]});
    for (theirs, ours) in POLICIES { out[theirs] = b["policies"][ours].clone(); }
    out
}
fn sent(b: &Value) -> Value {
    let mut out = Map::new();
    for (theirs, ours) in [("name", "name"), ("description", "description"), ("public", "public"), ("accepts", "types"), ("cache_max_age", "cache_seconds"), ("transforms", "pictures")] { if let Some(v) = b.get(theirs).filter(|v| !v.is_null()) { out.insert(ours.into(), v.clone()); } }
    // 0 is no limit of its own: the server's applies
    if let Some(most) = b.get("max_bytes") { out.insert("max_size".into(), most.as_i64().filter(|n| *n > 0).map_or(Value::Null, Value::from)); }
    let policies: Map<String, Value> = POLICIES.iter().filter_map(|(theirs, ours)| Some(((*ours).to_owned(), b.get(*theirs)?.clone()))).collect();
    out.insert("policies".into(), policies.into());
    out.into()
}
fn bucket(name: &str, rest: &str) -> String { format!("{BUCKETS}/{}{rest}", encode(name)) }
fn key(key: &str) -> String { key.split('/').map(encode).collect::<Vec<_>>().join("/") }

pub async fn answer(s: &S, method: &str, p: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    match (method, p) {
        ("GET", ["buckets"]) => Ok(json!({"data": s.all(BUCKETS).await?.iter().map(shown).collect::<Vec<_>>()}).into()),
        ("POST", ["buckets"]) => Ok(Answer::With(http::StatusCode::CREATED, shown(&s.ask("POST", BUCKETS, Some(sent(&body))).await?))),
        ("GET", ["buckets", name]) => Ok(shown(&s.get(&bucket(name, "")).await?).into()),
        ("PUT" | "PATCH", ["buckets", name]) => {
            let there = s.db().await?.query_opt("SELECT 1 FROM files.buckets WHERE name = $1", &[name]).await?.is_some();
            let mut wish = sent(&body);
            if there { return Ok(shown(&s.ask("PATCH", &bucket(name, ""), Some(wish)).await?).into()); }
            wish["name"] = (*name).into();
            Ok(shown(&s.ask("POST", BUCKETS, Some(wish)).await?).into())
        }
        ("DELETE", ["buckets", name]) => { let with = if asked(q, "files").is_some() || asked(q, "force").is_some() { "?files=delete" } else { "" }; s.ask("DELETE", &bucket(name, with), None).await?; done() }

        ("GET", ["buckets", name, "objects"]) => {
            let mut path = format!("/storage/v1/list/{}?limit={}", encode(name), crate::number(q, "limit", 200, 1, 1000));
            for part in ["prefix", "cursor"] { if let Some(v) = asked(q, part) { path += &format!("&{part}={}", encode(v)); } }
            Ok(s.get(&path).await?.into())
        }
        ("DELETE", ["buckets", name, "objects", rest @ ..]) if !rest.is_empty() => { s.ask("DELETE", &format!("/storage/v1/object/{}/{}", encode(name), rest.iter().map(|r| encode(r)).collect::<Vec<_>>().join("/")), None).await?; done() }
        ("GET", ["buckets", name, "object"]) => Ok(object(s, name, asked(q, "key").unwrap_or_default()).await?.into()),
        ("POST", ["buckets", name, "object", "move"]) => {
            let (from, to) = (text(&body, "source"), text(&body, "target"));
            s.ask("POST", &format!("/storage/v1/move/{}/{}", encode(name), key(from)), Some(json!({"to": to}))).await?;
            Ok(object(s, name, to).await?.into())
        }
        // a folder is there because of the files in it: an empty one is kept as a note, until something is in it
        ("POST", ["buckets", name, "folders"]) => {
            let prefix = text(&body, "prefix").trim_matches('/');
            if prefix.is_empty() || prefix.len() > 500 || prefix.contains("//") { return Err(Error::invalid("Give the folder a name.")); }
            s.send(Method::PUT, &format!("/storage/v1/object/{}/{}/.keep", encode(name), key(prefix)), HeaderMap::from_iter([(header::CONTENT_TYPE, "application/octet-stream".parse().map_err(Error::internal)?)]), Body::empty()).await?;
            Ok(json!({"prefix": format!("{prefix}/")}).into())
        }
        ("DELETE", ["buckets", name, "folders"]) => {
            let prefix = asked(q, "prefix").map(str::to_owned).unwrap_or_else(|| text(&body, "prefix").to_owned());
            let prefix = format!("{}/", prefix.trim_matches('/'));
            if prefix == "/" { return Err(Error::invalid("Say which folder.")); }
            let mut gone = 0;
            loop {
                let found = s.db().await?.query("SELECT name FROM files.objects WHERE bucket = $1 AND starts_with(name, $2) ORDER BY name LIMIT 500", &[name, &prefix]).await?;
                if found.is_empty() { break; }
                for row in &found { s.ask("DELETE", &format!("/storage/v1/object/{}/{}", encode(name), key(row.get(0))), None).await?; }
                gone += found.len();
            }
            Ok(json!({"deleted": gone}).into())
        }
        ("GET", ["buckets", name, "shares"]) => { let which = asked(q, "key").map(|k| format!("?key={}", encode(k))).unwrap_or_default(); Ok(json!({"data": s.all(&bucket(name, &format!("/shares{which}"))).await?}).into()) }
        ("POST", ["buckets", name, "shares"]) => Ok(s.ask("POST", &bucket(name, "/shares"), Some(body)).await?.into()),
        ("DELETE", ["buckets", name, "shares", id]) => { s.ask("DELETE", &bucket(name, &format!("/shares/{}", encode(id))), None).await?; done() }
        ("GET", ["storage-insights"]) => insights(s).await.map(Into::into),
        _ => Err(nothing()),
    }
}
async fn object(s: &S, name: &str, at: &str) -> Result<Value> {
    let row = s.db().await?.query_opt("SELECT jsonb_build_object('key', o.name, 'name', regexp_replace(o.name, '^.*/', ''), 'bucket', o.bucket, 'content_type', o.content_type, 'size', o.size, 'created', extract(epoch FROM o.created_at)::float8, 'modified', extract(epoch FROM o.updated_at)::float8, 'etag', o.etag,
        'owner_id', o.owner_id, 'metadata', o.metadata, 'visibility', CASE WHEN b.public THEN 'public' ELSE 'policy' END, 'shares', (SELECT count(*) FROM files.shares h WHERE h.bucket = o.bucket AND h.name = o.name AND h.revoked_at IS NULL AND h.expires_at > now()))
        FROM files.objects o JOIN files.buckets b ON b.name = o.bucket WHERE o.bucket = $1 AND o.name = $2", &[&name, &at]).await?.ok_or_else(|| Error::not_found("There is no such file."))?;
    let mut found: Value = row.get(0);
    let kind = text(&found, "content_type").to_owned();
    found["extension"] = text(&found, "name").rsplit_once('.').map(|(_, e)| format!(".{}", e.to_ascii_lowercase())).unwrap_or_default().into();
    found["url"] = format!("{}/storage/v1/files/{}/{}", s.url(), encode(name), key(at)).into();
    found["transformable"] = ["image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp"].contains(&kind.as_str()).into();
    let mut limits = s.get(&bucket(name, "")).await?["pictures"].take();
    limits["fits"] = json!(["contain", "cover", "fill"]);
    found["transforms"] = limits;
    found["provider"] = if s.app.settings.storage.bucket.is_some() { "s3" } else { "local" }.into();
    Ok(found)
}
async fn insights(s: &S) -> Result<Value> {
    let kind = "CASE WHEN o.content_type LIKE 'image/%' THEN 'Images' WHEN o.content_type LIKE 'video/%' THEN 'Video' WHEN o.content_type LIKE 'audio/%' THEN 'Audio' WHEN o.content_type = 'application/pdf' OR o.content_type LIKE 'text/%' OR o.content_type LIKE '%document%' THEN 'Documents' ELSE 'Other' END";
    let sql = format!("SELECT jsonb_build_object('bytes', (SELECT coalesce(sum(size), 0) FROM files.objects), 'files', (SELECT count(*) FROM files.objects), 'complete', true,
        'buckets', (SELECT coalesce(jsonb_agg(x ORDER BY (x->>'bytes')::bigint DESC), '[]') FROM (SELECT jsonb_build_object('name', b.name, 'public', b.public, 'files', count(o.name), 'bytes', coalesce(sum(o.size), 0), 'last_added', max(o.created_at)) x FROM files.buckets b LEFT JOIN files.objects o ON o.bucket = b.name GROUP BY b.name) y),
        'kinds', (SELECT coalesce(jsonb_agg(jsonb_build_object('kind', k, 'files', n, 'bytes', size) ORDER BY size DESC), '[]') FROM (SELECT {kind} k, count(*) n, sum(o.size) size FROM files.objects o GROUP BY 1) y),
        'largest', (SELECT coalesce(jsonb_agg(x), '[]') FROM (SELECT jsonb_build_object('bucket', bucket, 'key', name, 'size', size, 'content_type', content_type, 'modified', extract(epoch FROM updated_at)::float8) x FROM files.objects ORDER BY size DESC LIMIT 10) y),
        'added', (SELECT jsonb_agg(jsonb_build_object('t', d, 'files', coalesce(n, 0), 'bytes', coalesce(size, 0)) ORDER BY d) FROM generate_series(date_trunc('day', now()) - interval '29 days', date_trunc('day', now()), interval '1 day') d
            LEFT JOIN (SELECT date_trunc('day', created_at) at, count(*) n, sum(size) size FROM files.objects WHERE created_at >= date_trunc('day', now()) - interval '29 days' GROUP BY 1) a ON a.at = d))");
    Ok(s.row(&sql, &[]).await?.unwrap_or_default())
}

/// A file as Studio, for a preview or a download; pictures in another size with the same query as the project's own address.
pub async fn show(State(app): State<Arc<App>>, ctx: Admin, method: Method, Path((name, at)): Path<(String, String)>, RawQuery(query): RawQuery, headers: HeaderMap) -> Result<Response> {
    let query: String = query.unwrap_or_default().split('&').filter(|p| !p.is_empty() && !["apikey=", "token=", "access_token="].iter().any(|own| p.starts_with(own))).collect::<Vec<_>>().join("&");
    let mut answer = S { app, ctx: ctx.0 }.send(method, &format!("/storage/v1/files/{}/{}{}{query}", encode(&name), key(&at), if query.is_empty() { "" } else { "?" }), headers, Body::empty()).await?;
    answer.headers_mut().insert(header::CACHE_CONTROL, "private, no-cache".parse().map_err(Error::internal)?);
    Ok(answer)
}
pub async fn put(State(app): State<Arc<App>>, ctx: Admin, Path((name, at)): Path<(String, String)>, headers: HeaderMap, body: Body) -> Result<Response> {
    S { app, ctx: ctx.0 }.send(Method::PUT, &format!("/storage/v1/object/{}/{}", encode(&name), key(&at)), only(headers), body).await
}
fn only(headers: HeaderMap) -> HeaderMap { headers.into_iter().filter_map(|(n, v)| n.filter(|n| [header::CONTENT_TYPE, header::CONTENT_LENGTH].contains(n)).map(|n| (n, v))).collect() }
/// A person's picture: kept in a public bucket of its own, and written down with the person.
pub async fn avatar(State(app): State<Arc<App>>, ctx: Admin, Path(user): Path<String>, headers: HeaderMap, body: Body) -> Result<Response> {
    const BUCKET: &str = "avatars";
    let s = S { app, ctx: ctx.0 };
    let kind = headers.get(header::CONTENT_TYPE).and_then(|v| v.to_str().ok()).unwrap_or_default();
    let end = match kind { "image/png" => "png", "image/jpeg" => "jpg", "image/webp" => "webp", "image/gif" => "gif", _ => return Err(Error::invalid("A picture is a PNG, JPEG, WebP or GIF.")) };
    if s.db().await?.query_opt("SELECT 1 FROM auth.users WHERE id = $1", &[&user]).await?.is_none() { return Err(Error::not_found("There is no such user.")); }
    if s.db().await?.query_opt("SELECT 1 FROM files.buckets WHERE name = $1", &[&BUCKET]).await?.is_none() { s.ask("POST", BUCKETS, Some(json!({"name": BUCKET, "public": true, "types": ["image/*"], "max_size": 5 << 20, "description": "Pictures of people"}))).await?; }
    let at = format!("{user}/{}.{end}", kernel::id());
    let answer = s.send(Method::PUT, &format!("/storage/v1/object/{BUCKET}/{at}"), only(headers), body).await?;
    if !answer.status().is_success() { return Ok(answer); }
    let url = format!("{}/storage/v1/files/{BUCKET}/{at}", s.url());
    s.db().await?.execute("UPDATE auth.users SET avatar_url = $2, updated_at = now() WHERE id = $1", &[&user, &url]).await?;
    Ok(axum::Json(json!({"avatar_url": url})).into_response())
}
