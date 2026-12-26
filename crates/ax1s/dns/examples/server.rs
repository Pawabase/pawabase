//! A DNS server on this computer: `cargo run --example server`
//!
//! Then: `dig @127.0.0.1 -p 5300 www.example.com`, or `dig @127.0.0.1 -p 5300 time.live.test txt`

use ax1s_dns::{Answer, Data, Question, Record, Result, Server, Zone};
use std::time::{SystemTime, UNIX_EPOCH};

#[tokio::main]
async fn main() -> Result {
    let zone = Zone::new("example.com")
        .ttl("5m")
        .a("@", [203, 0, 113, 10])
        .cname("www", "example.com")
        .mx("@", 10, "mail.example.com")
        .txt("@", "v=spf1 -all")
        .a("*", [203, 0, 113, 11]);

    let bound = Server::new()
        .zone(zone)
        .answer(live)
        .bind("127.0.0.1:5300")
        .await?;
    println!("Answering on {}", bound.addr());
    bound.run().await
}

/// Answers `time.live.test` with the time, says that other names below `live.test` do not exist,
/// and refuses the names of others.
async fn live(ask: Question) -> Result<Answer> {
    match ask.name.as_str() {
        "time.live.test" => {
            let seconds = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs();
            Ok(Answer::of([Record::new(
                ask.name,
                "1s",
                Data::txt(seconds.to_string()),
            )]))
        }
        name if name.ends_with(".live.test") => Ok(Answer::missing()),
        _ => Ok(Answer::refused()),
    }
}
