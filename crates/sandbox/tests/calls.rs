//! The real runner in the real sandbox: what a function may do to others, and what it may not reach.

use base64::{Engine, engine::general_purpose::STANDARD};
use bytes::Bytes;
use pawabase_sandbox::{Failure, Host, Limits, Sandbox, pack};
use serde_json::{Value, json};
use std::{
    path::PathBuf,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
use tokio::sync::OnceCell;

/// Writes down what it is asked, and answers with it.
#[derive(Default)]
struct Asked(Mutex<Vec<String>>);
#[async_trait::async_trait]
impl Host for Asked {
    async fn ask(&self, request: http::Request<Bytes>) -> http::Response<Bytes> {
        self.0.lock().unwrap().push(request.uri().to_string());
        http::Response::new(Bytes::from(
            json!({"asked": request.uri().path()}).to_string(),
        ))
    }
}
fn limits() -> Limits {
    Limits {
        time: Duration::from_secs(10),
        at_once: 6,
        ..Default::default()
    }
}
fn kept() -> PathBuf {
    concat!(env!("CARGO_TARGET_TMPDIR"), "/runner").into()
}
async fn load(limits: Limits) -> Sandbox {
    static ONE: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());
    let _one = ONE.lock().await;
    kernel::crypto::choose_tls();
    Sandbox::load(
        concat!(env!("CARGO_MANIFEST_DIR"), "/../../runner/runner.wasm").as_ref(),
        &kept(),
        limits,
    )
    .await
    .unwrap()
}
fn packed(code: &str, body: &str) -> Bytes {
    let head = json!({"env": {"WHO": "world"}, "user": null, "method": "POST", "url": "http://localhost/functions/v1/x", "path": "/", "headers": {"content-type": "application/json"}, "event": null,
        "trigger": {"kind": "call"}, "bridge": {"url": "http://pawabase.internal", "word": "w"}});
    pack(&head, code, body.as_bytes())
}
async fn call(
    sandbox: &Sandbox,
    code: &str,
    seconds: f64,
) -> Result<(u16, String, Value), Failure> {
    let answer = sandbox
        .call(
            packed(code, r#"{"a":1}"#),
            Some(Duration::from_secs_f64(seconds)),
            Arc::new(Asked::default()),
        )
        .await?;
    let logs = serde_json::from_slice(
        &STANDARD
            .decode(&answer.headers()["x-pawabase-logs"])
            .unwrap(),
    )
    .unwrap();
    Ok((
        answer.status().as_u16(),
        String::from_utf8(answer.body().to_vec()).unwrap(),
        logs,
    ))
}
const HELLO: &str = "module.exports = async (request, { env }) => { console.log('hi'); return { hello: env.WHO, got: await request.json(), kept: (globalThis.kept = (globalThis.kept || 0) + 1) }; }";

static SHARED: OnceCell<()> = OnceCell::const_new();
async fn ready() {
    SHARED
        .get_or_init(|| async {
            load(limits()).await;
        })
        .await;
}

#[tokio::test]
async fn a_function_answers_and_leaves_nothing_behind() {
    ready().await;
    let sandbox = load(limits()).await;
    for _ in 0..3 {
        let (status, body, logs) = call(&sandbox, HELLO, 5.0).await.unwrap();
        assert_eq!(
            (status, body.as_str()),
            (200, r#"{"hello":"world","got":{"a":1},"kept":1}"#)
        );
        assert_eq!(logs, json!([["info", "hi"]]));
    }
}

// one thread: a function that never pauses would hold everything if it were not made to
#[tokio::test(flavor = "current_thread")]
async fn one_that_never_ends_is_ended_and_others_go_on() {
    ready().await;
    let sandbox = Arc::new(load(limits()).await);
    let stuck: Vec<_> = (0..3)
        .map(|_| {
            let s = sandbox.clone();
            tokio::spawn(async move {
                let t = Instant::now();
                (
                    call(&s, "module.exports = () => { for (;;) {} }", 2.0).await,
                    t.elapsed(),
                )
            })
        })
        .collect();
    tokio::time::sleep(Duration::from_millis(300)).await;
    for _ in 0..3 {
        assert_eq!(call(&sandbox, HELLO, 5.0).await.unwrap().0, 200);
    }
    for one in stuck {
        let (end, took) = one.await.unwrap();
        assert!(matches!(end, Err(Failure::Time)), "{end:?}");
        assert!(took < Duration::from_secs(4), "{took:?}");
    }
    tokio::time::sleep(Duration::from_millis(100)).await;
    assert_eq!(sandbox.free_places(), 6);
}

#[tokio::test(flavor = "multi_thread")]
async fn one_that_eats_memory_fails_alone() {
    ready().await;
    let sandbox = Arc::new(load(limits()).await);
    let hog = {
        let s = sandbox.clone();
        tokio::spawn(async move {
            call(&s, "module.exports = () => { const all = []; for (;;) all.push(new Uint8Array(1 << 20).fill(1)); }", 8.0).await
        })
    };
    for _ in 0..5 {
        assert_eq!(call(&sandbox, HELLO, 5.0).await.unwrap().0, 200);
    }
    match hog.await.unwrap() {
        Err(Failure::Crashed(_)) => {}
        Ok((500, ..)) => {}
        other => panic!("{other:?}"),
    }
    assert_eq!(call(&sandbox, HELLO, 5.0).await.unwrap().0, 200);
}

#[tokio::test(flavor = "multi_thread")]
async fn the_private_network_cannot_be_reached() {
    ready().await;
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();
    let reached = Arc::new(Mutex::new(0));
    {
        let reached = reached.clone();
        tokio::spawn(async move {
            loop {
                let (mut line, _) = listener.accept().await.unwrap();
                *reached.lock().unwrap() += 1;
                use tokio::io::{AsyncReadExt, AsyncWriteExt};
                let _ = line.read(&mut [0; 4096]).await; /* closing with something unread resets the line */
                let _ = line
                    .write_all(
                        b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\nconnection: close\r\n\r\nin",
                    )
                    .await;
            }
        });
    }
    let code = |url: &str| {
        format!(
            "module.exports = async () => {{ try {{ return 'reached ' + await (await fetch({url:?})).text(); }} catch (error) {{ console.log(String(error), String(error && error.cause)); return 'refused'; }} }}"
        )
    };
    let sandbox = load(limits()).await;
    for host in [
        "127.0.0.1",
        "localhost",
        "[::1]",
        "[::ffff:127.0.0.1]",
        "2130706433",
        "0.0.0.0",
    ] {
        assert_eq!(
            call(&sandbox, &code(&format!("http://{host}:{port}/")), 8.0)
                .await
                .unwrap()
                .1,
            "refused",
            "{host}"
        );
    }
    for url in [
        "http://10.0.0.1/",
        "http://192.168.1.1/",
        "http://172.16.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[64:ff9b::a9fe:a9fe]/",
        "http://[2002:7f00:1::]/",
    ] {
        let started = Instant::now();
        assert_eq!(
            call(&sandbox, &code(url), 8.0).await.unwrap().1,
            "refused",
            "{url}"
        );
        assert!(
            started.elapsed() < Duration::from_secs(2),
            "{url} was tried, not refused"
        );
    }
    assert_eq!(*reached.lock().unwrap(), 0);
    // the same address, when it is allowed: the test would notice a sandbox without any network
    let open = load(Limits {
        private_network: true,
        ..limits()
    })
    .await;
    let (_, answer, logs) = call(&open, &code(&format!("http://127.0.0.1:{port}/")), 8.0)
        .await
        .unwrap();
    assert_eq!(
        answer,
        "reached in",
        "{logs} (connections: {})",
        reached.lock().unwrap()
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn the_project_is_answered_here_and_never_over_the_network() {
    ready().await;
    let (sandbox, host) = (load(limits()).await, Arc::new(Asked::default()));
    let code = "module.exports = async () => { const out = []; for (const url of ['http://pawabase.internal/can', 'http://PAWABASE.internal:8080/x', 'https://pawabase.internal/y', 'http://pawabase.internal./z']) out.push((await (await fetch(url)).json()).asked); return out; }";
    let answer = sandbox
        .call(packed(code, ""), None, host.clone())
        .await
        .unwrap();
    assert_eq!(answer.body(), &Bytes::from(r#"["/can","/x","/y","/z"]"#));
    assert_eq!(host.0.lock().unwrap().len(), 4);
}

#[tokio::test(flavor = "multi_thread")]
async fn an_answer_has_a_largest_size_and_waiting_has_an_end() {
    ready().await;
    let sandbox = Arc::new(
        load(Limits {
            at_once: 1,
            max_answer: 1 << 20,
            ..limits()
        })
        .await,
    );
    let large = call(&sandbox, "module.exports = () => 'x'.repeat(2 << 20)", 8.0).await;
    assert!(matches!(large, Err(Failure::TooLarge)), "{large:?}");
    let slow = {
        let s = sandbox.clone();
        tokio::spawn(async move {
            call(
                &s,
                "module.exports = () => new Promise(done => setTimeout(() => done('ok'), 1500))",
                5.0,
            )
            .await
        })
    };
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert!(matches!(
        call(&sandbox, HELLO, 0.3).await,
        Err(Failure::Busy)
    ));
    assert_eq!(slow.await.unwrap().unwrap().1, "ok");
}
