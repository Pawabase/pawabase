//! Two jobs, until Ctrl-C.
//!
//! ```sh
//! cargo run -p ax1s-scheduler --example simple
//! ```

use ax1s_core::Result;
use ax1s_scheduler::{Run, Scheduler};

async fn beat() -> Result {
    println!("still here");
    Ok(())
}

async fn report(run: Run) -> Result {
    println!("{} for {}", run.name, run.planned.format("%H:%M:%S %Z"));
    Ok(())
}

#[tokio::main]
async fn main() -> Result {
    println!("Press Ctrl-C to stop.");
    Scheduler::new()
        .zone("Africa/Lagos")
        .every("2s", "heartbeat", beat)
        .cron("*/5 * * * * *", "report", report)
        .timeout("1s")
        .run()
        .await?;
    println!("Stopped.");
    Ok(())
}
