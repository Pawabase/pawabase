//! Two servers in one program that share a database: each time runs on one of them.
//!
//! ```sh
//! cargo run -p ax1s-scheduler --example across --features sqlite
//! ```

use ax1s_core::Result;
use ax1s_db::Db;
use ax1s_scheduler::{Handle, Run, Scheduler};

fn server(name: &'static str, db: &Db) -> Result<Handle> {
    let work = move |run: Run| async move {
        println!("{}  on server {name}", run.planned.format("%H:%M:%S"));
        Ok(())
    };
    Scheduler::new()
        .once_across(db)
        .every("1s", "tick", work)
        .start()
}

#[tokio::main]
async fn main() -> Result {
    let db = Db::connect("sqlite::memory:").await?;
    let servers = [server("one", &db)?, server("two", &db)?];
    tokio::time::sleep(std::time::Duration::from_secs(5)).await;
    for server in servers {
        server.stop().await;
    }
    Ok(())
}
