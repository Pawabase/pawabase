//! Against something that speaks S3 and checks every signature its own way.
mod common;
use axum::{
    Router,
    body::Bytes,
    extract::{Request, State},
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    routing::any,
};
use common::*;
use hmac::{Hmac, Mac};
use kernel::{App, settings::Storage, testing};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, HashMap},
    sync::{Arc, Mutex},
};

const SECRET: &str = "the store's secret";
#[derive(Default)]
struct Fake {
    blobs: Mutex<HashMap<String, Vec<u8>>>,
    /// Answers this many requests with an error first.
    broken: Mutex<u32>,
    seen: Mutex<Vec<String>>,
}
fn mac(key: &[u8], text: &str) -> Vec<u8> {
    let mut m = Hmac::<Sha256>::new_from_slice(key).unwrap();
    m.update(text.as_bytes());
    m.finalize().into_bytes().to_vec()
}
/// The signature a request should have, from what arrived: its raw path, its raw query and the headers it says it signed.
fn expected(
    method: &str,
    path: &str,
    query: &BTreeMap<String, String>,
    headers: &HeaderMap,
    signed: &str,
    scope: &str,
    date: &str,
    body: &str,
) -> String {
    let query = query
        .iter()
        .filter(|(k, _)| *k != "X-Amz-Signature")
        .map(|(k, v)| format!("{k}={v}"))
        .collect::<Vec<_>>()
        .join("&");
    let lines: String = signed
        .split(';')
        .map(|h| format!("{h}:{}\n", headers[h].to_str().unwrap()))
        .collect();
    let text = format!(
        "AWS4-HMAC-SHA256\n{date}\n{scope}\n{}",
        hex::encode(Sha256::digest(format!(
            "{method}\n{path}\n{query}\n{lines}\n{signed}\n{body}"
        )))
    );
    let key = scope
        .split('/')
        .fold(format!("AWS4{SECRET}").into_bytes(), |key, part| {
            mac(&key, part)
        });
    hex::encode(mac(&key, &text))
}
async fn s3(State(fake): State<Arc<Fake>>, request: Request) -> Response {
    let (parts, body) = request.into_parts();
    let body: Bytes = axum::body::to_bytes(body, 1 << 30).await.unwrap();
    let path = parts.uri.path().to_owned();
    let query: BTreeMap<String, String> = parts
        .uri
        .query()
        .unwrap_or_default()
        .split('&')
        .filter_map(|p| p.split_once('='))
        .map(|(k, v)| (k.into(), v.into()))
        .collect();
    fake.seen
        .lock()
        .unwrap()
        .push(format!("{} {path}", parts.method));
    let refused =
        |why: &str| (StatusCode::FORBIDDEN, format!("<Error>{why}</Error>")).into_response();
    let get = |name: &str| {
        parts
            .headers
            .get(name)
            .map(|v| v.to_str().unwrap().to_owned())
    };
    let good = if let Some(auth) = get("authorization") {
        let part = |name: &str| {
            auth.split_once(name)
                .unwrap()
                .1
                .split(',')
                .next()
                .unwrap()
                .trim()
                .to_owned()
        };
        let said = get("x-amz-content-sha256").unwrap();
        if said != hex::encode(Sha256::digest(&body)) {
            return refused("XAmzContentSHA256Mismatch");
        }
        let signed = part("SignedHeaders=");
        // whatever steers a request must be under the signature
        if parts.headers.keys().any(|k| {
            k.as_str().starts_with("x-amz-") && !signed.split(';').any(|s| s == k.as_str())
        }) {
            return refused("unsigned header");
        }
        part("Signature=")
            == expected(
                parts.method.as_str(),
                &path,
                &query,
                &parts.headers,
                &signed,
                part("Credential=").split_once('/').unwrap().1,
                &get("x-amz-date").unwrap(),
                &said,
            )
    } else if let Some(signature) = query.get("X-Amz-Signature") {
        let plain = |name: &str| query[name].replace("%2F", "/").replace("%3B", ";");
        *signature
            == expected(
                parts.method.as_str(),
                &path,
                &query,
                &parts.headers,
                &plain("X-Amz-SignedHeaders"),
                plain("X-Amz-Credential").split_once('/').unwrap().1,
                &plain("X-Amz-Date"),
                "UNSIGNED-PAYLOAD",
            )
    } else {
        false
    };
    if !good {
        return refused("SignatureDoesNotMatch");
    }
    {
        let mut broken = fake.broken.lock().unwrap();
        if *broken > 0 {
            *broken -= 1;
            return StatusCode::SERVICE_UNAVAILABLE.into_response();
        }
    }
    let mut blobs = fake.blobs.lock().unwrap();
    match parts.method.as_str() {
        "PUT" => {
            let bytes = match get("x-amz-copy-source") {
                Some(from) => match blobs.get(&from) {
                    Some(bytes) => bytes.clone(),
                    None => return StatusCode::NOT_FOUND.into_response(),
                },
                None => body.to_vec(),
            };
            blobs.insert(path, bytes);
            StatusCode::OK.into_response()
        }
        "DELETE" => {
            blobs.remove(&path);
            StatusCode::NO_CONTENT.into_response()
        }
        "HEAD" => blobs
            .get(&path)
            .map_or(StatusCode::NOT_FOUND.into_response(), |b| {
                b.clone().into_response()
            }),
        _ => {
            let Some(blob) = blobs.get(&path) else {
                return StatusCode::NOT_FOUND.into_response();
            };
            match get("range").and_then(|r| {
                let (a, b) = r.strip_prefix("bytes=")?.split_once('-')?;
                Some((a.parse::<usize>().ok()?, b.parse::<usize>().ok()?))
            }) {
                Some((from, to)) => (
                    StatusCode::PARTIAL_CONTENT,
                    blob[from..(to + 1).min(blob.len())].to_vec(),
                )
                    .into_response(),
                None => blob.clone().into_response(),
            }
        }
    }
}
async fn started(name: &str) -> (Server, Arc<Fake>) {
    let fake = Arc::new(Fake::default());
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let endpoint = format!("http://{}", listener.local_addr().unwrap());
    let routes: Router = Router::new().fallback(any(s3)).with_state(fake.clone());
    tokio::spawn(async move { axum::serve(listener, routes).await.unwrap() });
    // made once for its database, then opened with a store
    drop(testing::app(name, &[pawabase_files::MIGRATIONS]).await);
    let storage = Storage {
        bucket: Some("shop".into()),
        region: "eu-west-1".into(),
        endpoint: Some(endpoint),
        access_key: Some("AK".into()),
        secret_key: Some(SECRET.into()),
        prefix: "live/files".into(),
    };
    let app = App::open(
        kernel::settings::Settings {
            storage,
            ..testing::settings(name)
        },
        &[pawabase_files::MIGRATIONS],
    )
    .await
    .unwrap();
    (on(app).await, fake)
}

#[tokio::test(flavor = "multi_thread")]
async fn through_us() {
    let (s, fake) = started("files_s3").await;
    s.bucket(json!({"name": "docs"})).await;
    let long: Vec<u8> = (0..300_000u32).map(|i| i as u8).collect();
    *fake.broken.lock().unwrap() = 2;
    let made = put(
        &s.http,
        "/storage/v1/object/docs/a/b.bin",
        "application/octet-stream",
        long.clone(),
    )
    .await;
    assert_eq!(made.status, 201, "{}", made.json());
    assert!(
        fake.blobs
            .lock()
            .unwrap()
            .keys()
            .all(|k| k.starts_with("/shop/live/files/") && !k.contains("b.bin"))
    );
    assert!(s.http.get("/storage/v1/object/docs/a/b.bin").await.body == long);
    assert_eq!(
        send(
            &s.http,
            "GET",
            "/storage/v1/object/docs/a/b.bin",
            &[("range", "bytes=299990-")],
            ""
        )
        .await
        .body,
        long[299_990..]
    );
    assert_eq!(
        put(&s.http, "/storage/v1/object/docs/empty", "text/plain", "")
            .await
            .status,
        201
    );
    assert_eq!(s.http.get("/storage/v1/object/docs/empty").await.body, b"");
    // a store that is away: no file, and the address it had is let go
    *fake.broken.lock().unwrap() = 3;
    assert_eq!(
        put(&s.http, "/storage/v1/object/docs/c", "text/plain", "x")
            .await
            .status,
        500
    );
    assert_eq!(s.http.get("/storage/v1/object/docs/c").await.status, 404);
    assert_eq!(
        s.http
            .ask("DELETE", "/storage/v1/object/docs/a/b.bin", Value::Null)
            .await
            .status,
        204
    );
    s.until("the bytes are gone from the store", async || {
        fake.blobs.lock().unwrap().len() == 1
            && s.count("SELECT count(*) FROM files.loose").await == 0
    })
    .await;
    assert_eq!(s.on_disk(), 0);
}

#[tokio::test(flavor = "multi_thread")]
async fn straight_to_the_store() {
    let (s, fake) = started("files_direct").await;
    s.homes().await;
    let (ada, stranger, http) = (s.person("ada"), s.stranger(), reqwest::Client::new());
    let sign = "/storage/v1/sign/homes/ada/a.png";
    let made = ada.post(sign, json!({"method": "PUT", "direct": true, "size": PNG.len(), "content_type": "image/png"})).await;
    assert_eq!(made.status, 200, "{}", made.json());
    let made = made.json();
    let complete = made["complete"]
        .as_str()
        .unwrap()
        .replace("http://localhost:8000", "");
    assert_eq!(
        stranger.post(&complete, Value::Null).await.json()["error"],
        "not_uploaded"
    );
    let upload = |body: Vec<u8>, kind: &'static str| {
        http.put(made["url"].as_str().unwrap())
            .header("content-type", kind)
            .body(body)
            .send()
    };
    assert_eq!(
        upload(vec![0; PNG.len() + 1], "image/png")
            .await
            .unwrap()
            .status(),
        403,
        "the size is signed"
    );
    assert_eq!(
        upload(PNG.to_vec(), "text/html").await.unwrap().status(),
        403,
        "so is the type"
    );
    assert_eq!(
        upload(PNG.to_vec(), "image/png").await.unwrap().status(),
        200
    );
    assert_eq!(
        stranger
            .post(&complete.replace("a.png", "b.png"), Value::Null)
            .await
            .status,
        403
    );
    assert_eq!(stranger.post(&complete, Value::Null).await.status, 201);
    // writing to the store again changes nothing about the file
    assert_eq!(
        upload(vec![b'<'; PNG.len()], "image/png")
            .await
            .unwrap()
            .status(),
        200
    );
    assert_eq!(
        ada.get("/storage/v1/object/homes/ada/a.png").await.body,
        PNG
    );
    let read = ada.post(sign, json!({"direct": true})).await.json();
    assert_eq!(
        http.get(read["url"].as_str().unwrap())
            .send()
            .await
            .unwrap()
            .bytes()
            .await
            .unwrap(),
        PNG
    );
    let changed = read["url"]
        .as_str()
        .unwrap()
        .replace("X-Amz-Expires=300", "X-Amz-Expires=3000");
    assert_eq!(http.get(changed).send().await.unwrap().status(), 403);
    // what is not what it says is not taken
    let page = ada
        .post(
            "/storage/v1/sign/homes/ada/p.png",
            json!({"method": "PUT", "direct": true, "size": 6, "content_type": "image/png"}),
        )
        .await
        .json();
    assert_eq!(
        http.put(page["url"].as_str().unwrap())
            .header("content-type", "image/png")
            .body("<html>")
            .send()
            .await
            .unwrap()
            .status(),
        200
    );
    assert_eq!(
        stranger
            .post(
                &page["complete"]
                    .as_str()
                    .unwrap()
                    .replace("http://localhost:8000", ""),
                Value::Null
            )
            .await
            .status,
        415
    );
    // never finished: it goes once it is due
    s.app
        .db()
        .await
        .unwrap()
        .batch_execute("UPDATE files.loose SET due = now()")
        .await
        .unwrap();
    s.until("only the file is left", async || {
        fake.blobs.lock().unwrap().len() == 1
    })
    .await;
}
