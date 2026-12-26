//! How fast functions are here: `ESBUILD=... cargo run --release -p pawabase-functions --example measure [calls at once]`. Needs the test database.

use futures::StreamExt;
use kernel::{
    App,
    settings::Settings,
    testing::{self, Client, SECRET},
};
use pawabase_functions::{MIGRATIONS, Options, install_with, process};
use serde_json::{Value, json};
use std::time::{Duration, Instant};

fn memory(pid: &str) -> f64 {
    std::process::Command::new("ps")
        .args(["-o", "rss=", "-p", pid])
        .output()
        .ok()
        .and_then(|o| {
            String::from_utf8_lossy(&o.stdout)
                .trim()
                .parse::<f64>()
                .ok()
        })
        .unwrap_or(0.0)
        / 1024.0
}
async fn child(client: &Client) -> String {
    client.get("/functions/v1/manage/stats").await.json()["process"]["pid"].to_string()
}
fn ms(times: &mut [Duration], part: f64) -> f64 {
    times.sort();
    times[((times.len() - 1) as f64 * part) as usize].as_secs_f64() * 1000.0
}

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    if std::env::args().nth(1).as_deref() == Some("functions") {
        return process::main(process::Settings::read()?).await;
    }
    let at_once = std::env::args()
        .nth(1)
        .and_then(|n| n.parse().ok())
        .unwrap_or(16);
    let first = testing::app("fn_measure", &[MIGRATIONS]).await;
    let settings = Settings {
        data: std::env::temp_dir().join("pawabase-measure"),
        functions: kernel::settings::Functions {
            at_once,
            ..first.settings.functions.clone()
        },
        ..first.settings.clone()
    };
    let started = Instant::now();
    process::prepare(&settings).await?;
    println!(
        "making the runner ready for this machine: {:.1} s (0 when it was already)",
        started.elapsed().as_secs_f64()
    );
    let app = App::open(settings, &[MIGRATIONS]).await?;
    let router = install_with(&app, Options::new()?).await?;
    app.work();
    let client = Client::new(&app, router, SECRET);
    for (name, source) in [
        ("hello", "export default () => ({ hello: 'world' })"),
        (
            "large",
            "import { z } from 'zod'; export default () => ({ ok: z.string().safeParse('a').success })",
        ),
    ] {
        let made = client
            .post(
                "/functions/v1/manage/functions",
                json!({"name": name, "source": source}),
            )
            .await;
        anyhow::ensure!(made.status == 201, "{}", made.json());
    }
    let call = async |name: &str| {
        let at = Instant::now();
        let answer = client
            .post(&format!("/functions/v1/{name}"), Value::Null)
            .await;
        assert_eq!(answer.status, 200, "{}", answer.json());
        at.elapsed()
    };
    println!(
        "first call, with the process started for it: {:.0} ms",
        call("hello").await.as_secs_f64() * 1000.0
    );
    let pid = child(&client).await;
    println!("the process after one call: {:.0} MB", memory(&pid));
    for name in ["hello", "large"] {
        let mut times = Vec::new();
        for _ in 0..200 {
            times.push(call(name).await);
        }
        println!(
            "{name}, one after the other: median {:.1} ms, 95% {:.1} ms, best {:.1} ms",
            ms(&mut times, 0.5),
            ms(&mut times, 0.95),
            ms(&mut times, 0.0)
        );
    }
    let (count, started) = (3000, Instant::now());
    let mut times: Vec<Duration> = futures::stream::iter(0..count)
        .map(|_| call("hello"))
        .buffer_unordered(at_once)
        .collect()
        .await;
    println!(
        "{at_once} at once: {:.0} calls a second, median {:.1} ms, 95% {:.1} ms",
        f64::from(count) / started.elapsed().as_secs_f64(),
        ms(&mut times, 0.5),
        ms(&mut times, 0.95)
    );
    println!("the process right after: {:.0} MB", memory(&pid));
    tokio::time::sleep(Duration::from_secs(5)).await;
    println!(
        "the process after 5 s of rest: {:.0} MB; Core: {:.0} MB",
        memory(&pid),
        memory(&std::process::id().to_string())
    );
    Ok(())
}
