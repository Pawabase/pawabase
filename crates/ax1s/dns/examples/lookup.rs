//! Looks up a name on the internet: `cargo run --example lookup -- example.com mx`

use ax1s_dns::{Dns, Kind, Result};

#[tokio::main]
async fn main() -> Result {
    let mut words = std::env::args().skip(1);
    let name = words.next().unwrap_or_else(|| "example.com".into());
    let dns = Dns::system()?;

    if let Some(kind) = words.next() {
        for record in dns.lookup(&name, kind.parse()?).await? {
            println!("{record}");
        }
        return Ok(());
    }
    for kind in [
        Kind::A,
        Kind::Aaaa,
        Kind::Mx,
        Kind::Txt,
        Kind::Ns,
        Kind::Soa,
        Kind::Caa,
    ] {
        for record in dns.lookup(&name, kind).await? {
            println!("{record}");
        }
    }
    Ok(())
}
