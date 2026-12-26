//! How long a call takes, and how much of it is work: `speed <runner.wasm> <folder for the compiled one> [how many at once]`.

use bytes::Bytes;
use pawabase_sandbox::{Host, Limits, Sandbox, pack};
use serde_json::json;
use std::{
    sync::Arc,
    time::{Duration, Instant},
};

struct Row;
#[async_trait::async_trait]
impl Host for Row {
    async fn ask(&self, _: http::Request<Bytes>) -> http::Response<Bytes> {
        http::Response::builder()
            .header("content-type", "application/json")
            .body(Bytes::from_static(br#"{"id":"1","title":"a row"}"#))
            .unwrap()
    }
}
/// User and system time of this process so far, in ms (Linux).
fn worked() -> (f64, f64) {
    let stat = std::fs::read_to_string("/proc/self/stat").unwrap_or_default();
    let parts: Vec<f64> = stat
        .rsplit(')')
        .next()
        .unwrap_or_default()
        .split_whitespace()
        .skip(11)
        .take(2)
        .filter_map(|v| v.parse().ok())
        .collect();
    if let [user, system] = parts[..] {
        (user * 10.0, system * 10.0)
    } else {
        (0.0, 0.0)
    }
}
#[tokio::main]
async fn main() -> anyhow::Result<()> {
    let args: Vec<String> = std::env::args().collect();
    let at_once: usize = args.get(3).and_then(|n| n.parse().ok()).unwrap_or(1);
    let sandbox = Arc::new(
        Sandbox::load(
            args[1].as_ref(),
            args[2].as_ref(),
            Limits {
                at_once: 16,
                ..Default::default()
            },
        )
        .await?,
    );
    for (name, code) in [
        ("plain", "module.exports = () => ({ hello: 'world' })"),
        (
            "reads a row",
            "module.exports = async (request, { pawabase }) => ({ title: (await pawabase.from('t').get('1')).title })",
        ),
        (
            "clock",
            "const a = performance.now(); let n = 0; for (let i = 0; i < 1e6; i++) n += i; module.exports = () => ({ ms: performance.now() - a })",
        ),
    ] {
        let head = json!({"env": {"PAWABASE_URL": "http://localhost", "PAWABASE_PROJECT": "core", "PAWABASE_KEY": "k"}, "user": null, "method": "POST", "url": "http://localhost/functions/v1/x", "path": "/", "headers": {}, "event": null, "trigger": {"kind": "call"}, "bridge": {"url": "http://pawabase.internal", "word": "w"}});
        let packed = pack(&head, code, b"{}");
        let first = sandbox
            .call(packed.clone(), None, Arc::new(Row))
            .await
            .map_err(|e| anyhow::anyhow!("{e:?}"))?;
        let (before, began, mut all) = (worked(), Instant::now(), tokio::task::JoinSet::new());
        for _ in 0..at_once {
            let (sandbox, packed) = (sandbox.clone(), packed.clone());
            all.spawn(async move {
                let mut n = 0;
                while began.elapsed() < Duration::from_secs(5) {
                    sandbox
                        .call(packed.clone(), None, Arc::new(Row))
                        .await
                        .unwrap();
                    n += 1;
                }
                n
            });
        }
        let calls = all.join_all().await.into_iter().sum::<u32>() as f64;
        let after = worked();
        println!(
            "{name}: {:.0}/s, each {:.2} ms of work and {:.2} ms of the system's; {}",
            calls / began.elapsed().as_secs_f64(),
            (after.0 - before.0) / calls,
            (after.1 - before.1) / calls,
            String::from_utf8_lossy(first.body())
        );
    }
    Ok(())
}
