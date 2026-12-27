//! How many jobs a second each store takes in and hands out, on your machine.
//!
//! ```sh
//! cargo run --release --example speed --all-features -- memory: redis://127.0.0.1 postgres://localhost/test sqlite:speed.db
//! ```
//!
//! It keeps its jobs apart: under the prefix `speed`, or in the table `ax1s_speed`.

use ax1s_queue::{Error, Job, Queue, Result, Task, Worker};
use serde::{Deserialize, Serialize};
use std::{
    sync::{
        Arc,
        atomic::{AtomicU32, Ordering::Relaxed},
    },
    time::{Duration, Instant},
};

#[derive(Serialize, Deserialize, Job)]
struct Count {
    number: u32,
    text: String,
}

fn count(number: u32) -> Count {
    Count { number, text: "a job about as long as most jobs are".into() }
}

#[tokio::main]
async fn main() -> Result {
    let mut addresses: Vec<String> = std::env::args().skip(1).collect();
    if addresses.is_empty() {
        addresses.push("memory:".into());
    }
    println!("{:<10} {:>14} {:>14} {:>14}", "jobs/s", "push", "push_many", "run");
    for address in addresses {
        let kind = address.split(':').next().unwrap_or_default().to_owned();
        let queue = open(&address).await?;
        queue.clear().await?;
        // Small test servers have little memory, and these jobs should not fill it.
        let most = match kind.as_str() {
            "memory" => 500_000,
            "mysql" => 5_000,
            _ => 20_000,
        };
        let (one, many, run) = measure(&queue, most).await?;
        println!("{kind:<10} {one:>14.0} {many:>14.0} {run:>14.0}");
        queue.clear().await?;
    }
    Ok(())
}

async fn open(address: &str) -> Result<Queue> {
    match address.split(':').next().unwrap_or_default() {
        #[cfg(feature = "redis")]
        "redis" => Queue::redis(address).prefix("speed").await,
        #[cfg(feature = "db")]
        "postgres" | "mysql" | "sqlite" => {
            Queue::db(&ax1s_db::Db::connect(address).await?).table("ax1s_speed").await
        }
        "memory" => Ok(Queue::memory()),
        other => Err(Error::invalid(format!("There is no \"{other}:\" in this build."))),
    }
}

/// Jobs a second: pushed one by one from 64 tasks, pushed 1000 at a time, and run.
async fn measure(queue: &Queue, most: u32) -> Result<(f64, f64, f64)> {
    const TIME: Duration = Duration::from_secs(2);
    let start = Instant::now();
    let pushed = Arc::new(AtomicU32::new(0));
    let mut tasks = tokio::task::JoinSet::new();
    for _ in 0..64 {
        let (queue, pushed) = (queue.clone(), pushed.clone());
        tasks.spawn(async move {
            while start.elapsed() < TIME && pushed.load(Relaxed) < most {
                queue.push(count(pushed.fetch_add(1, Relaxed))).await?;
            }
            Ok::<_, Error>(())
        });
    }
    while let Some(ended) = tasks.join_next().await {
        ended??;
    }
    let one = f64::from(pushed.load(Relaxed)) / start.elapsed().as_secs_f64();

    let (start, mut many) = (Instant::now(), 0);
    while start.elapsed() < TIME && many < most {
        queue.push_many((many..many + 1000).map(count)).await?;
        many += 1000;
    }
    let rate = f64::from(many) / start.elapsed().as_secs_f64();

    // One worker, until all are done or the time is up.
    let done = Arc::new(AtomicU32::new(0));
    let (count, all) = (done.clone(), many + pushed.load(Relaxed));
    let worker = Worker::new(queue.clone()).concurrency(1000).on(move |job: Task<Count>| {
        std::hint::black_box((job.number, &job.text));
        count.fetch_add(1, Relaxed);
        async { Ok(()) }
    });
    let (start, seen) = (Instant::now(), done.clone());
    let mut took = Duration::ZERO;
    worker
        .run_until(async {
            while start.elapsed() < TIME * 2 && seen.load(Relaxed) < all {
                tokio::time::sleep(Duration::from_millis(2)).await;
            }
            took = start.elapsed();
        })
        .await?;
    Ok((one, rate, f64::from(done.load(Relaxed)) / took.as_secs_f64()))
}
