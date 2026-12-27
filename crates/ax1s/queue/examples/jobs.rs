//! A queue with two kinds of jobs: one that needs a few tries, and one that is hopeless.
//!
//! ```sh
//! cargo run --example jobs
//! cargo run --example jobs --features redis -- redis://127.0.0.1
//! ```

use ax1s_queue::{Backoff, Error, Job, Queue, Result, Task, Worker};
use serde::{Deserialize, Serialize};
use std::time::Duration;

#[derive(Serialize, Deserialize, Job)]
#[job(name = "welcome", retries = 5)]
struct WelcomeEmail {
    to: String,
}

#[derive(Serialize, Deserialize, Job)]
#[job(queue = "pictures", timeout = "1m")]
struct ResizePicture {
    path: String,
}

/// Something that jobs share.
struct Mailer {
    from: &'static str,
}

async fn send_welcome(job: Task<WelcomeEmail>) -> Result {
    if !job.to.contains('@') {
        return Err(job.give_up(Error::invalid("This is not an email address.")));
    }
    if job.attempt() < 3 {
        println!("  try {}: the mail server is busy", job.attempt());
        return Err(Error::unavailable("The mail server is busy."));
    }
    let mailer: &Mailer = job.get()?;
    println!("  {} writes to {}", mailer.from, job.to);
    Ok(())
}

async fn resize(job: Task<ResizePicture>) -> Result {
    println!("  makes {} smaller", job.path);
    Ok(())
}

#[tokio::main]
async fn main() -> Result {
    let address = std::env::args().nth(1).unwrap_or_else(|| "memory:".into());
    let queue = Queue::open(&address).await?;

    queue.push(WelcomeEmail { to: "ada@example.com".into() }).await?;
    queue.push(WelcomeEmail { to: "nobody".into() }).await?;
    queue.push(ResizePicture { path: "cat.png".into() }).delay("500ms").unique("cat.png").await?;
    let twice = queue.push(ResizePicture { path: "cat.png".into() }).unique("cat.png").await?;
    println!("pushed; the second cat is a duplicate: {}", twice.duplicate);

    // A real one would end with `.run().await`, and go on until Ctrl-C.
    Worker::new(queue.clone())
        .on(send_welcome)
        .on(resize)
        .with(Mailer { from: "hello@example.com" })
        .concurrency(20)
        .backoff(Backoff::new("100ms", "1m"))
        .run_until(tokio::time::sleep(Duration::from_secs(2)))
        .await?;

    for job in queue.failed().await? {
        println!("failed: {} {}: {}", job.name, job.payload, job.error);
        queue.forget(&job.id).await?;
    }
    Ok(())
}
