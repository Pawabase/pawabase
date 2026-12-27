//! How many small queries a second, one after the other and 32 at once.
//!
//! `cargo run --release -p ax1s-db --all-features --example speed -- postgres://… mysql://… sqlite:…`

use ax1s_db::{Db, Result, sql};
use std::time::{Duration, Instant};

async fn ask(db: Db, until: Instant) -> Result<u64> {
    let mut count = 0;
    while Instant::now() < until {
        let n = count as i64;
        db.one::<(i64, String)>(sql!("select {n} + 0, 'some text'")).await?;
        count += 1;
    }
    Ok(count)
}

#[tokio::main]
async fn main() -> Result {
    for url in std::env::args().skip(1) {
        let db = Db::options(url).connections(16).connect().await?;
        for at_once in [1, 32] {
            let time = Duration::from_secs(2);
            let until = Instant::now() + time;
            let tasks: Vec<_> =
                (0..at_once).map(|_| tokio::spawn(ask(db.clone(), until))).collect();
            let mut total = 0;
            for task in tasks {
                total += task.await??;
            }
            println!("{db:?}, {at_once} at once: {} a second", total / time.as_secs());
        }
    }
    Ok(())
}
