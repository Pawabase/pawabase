# ax1s-dns

DNS lookups and a DNS server, written from scratch. It needs `tokio` and nothing else of AX1S but its errors.

```sh
cargo add ax1s-dns
```

## Lookups

```rust,no_run
use ax1s_dns::{Dns, Kind, Result};

#[tokio::main]
async fn main() -> Result {
    let dns = Dns::system()?;                    // or Dns::new(["1.1.1.1", "8.8.8.8"])

    dns.ip("example.com").await?;                // Vec<IpAddr>, IPv4 first
    dns.ipv4("example.com").await?;              // Vec<Ipv4Addr>
    dns.ipv6("example.com").await?;              // Vec<Ipv6Addr>
    dns.mx("example.com").await?;                // Vec<Mx>, the first choice first
    dns.txt("example.com").await?;               // Vec<String>
    dns.cname("www.example.com").await?;         // Option<String>
    dns.ns("example.com").await?;                // Vec<String>
    dns.caa("example.com").await?;               // Vec<Caa>
    dns.srv("_sip._tcp.example.com").await?;     // Vec<Srv>, in the order to try them
    dns.soa("example.com").await?;               // Option<Soa>
    dns.ptr([1, 1, 1, 1].into()).await?;         // Vec<String>, the names of an address
    dns.lookup("example.com", Kind::from(65)).await?; // Vec<Record>, any kind
    Ok(())
}
```

**A name that does not exist is an empty list, not an error.** So is a name without this kind of record. The errors are:

| Kind | When |
| --- | --- |
| `unavailable` | No server could answer: it could not be reached, refused, or failed (SERVFAIL) |
| `timeout` | No server answered in time |
| `invalid` | The text is not a DNS name |

Check that someone owns a domain. This always asks the server, so a text that was just added is seen:

```rust,no_run
# async fn example(dns: ax1s_dns::Dns, token: String) -> ax1s_dns::Result {
if dns.has_txt("_verify.example.com", &token).await? {
    println!("It is theirs.");
}
# Ok(()) }
```

### Options

| | Without it | |
| --- | --- | --- |
| `.timeout("2s")` | 2 seconds | How long to wait for one server, once |
| `.retries(2)` | 2 | How many more times to go through all servers |
| `.cache(1000)` | 1000 | How many answers to keep. They are kept as long as they say, at most a day; "nothing there" at most five minutes |
| `.no_cache()` | | Asks every time |

A `Dns` is cheap to clone, and clones share what they keep. `Dns::system()` reads `/etc/resolv.conf`; where there is none, as on Windows, it is an `unavailable` error. Servers may have a port: `"127.0.0.1:5300"`. A text that is not an address panics, because it is in your code; for text from elsewhere use `text.parse::<IpAddr>()?`.

## Your own server

```rust,no_run
use ax1s_dns::{Result, Server, Zone};

#[tokio::main]
async fn main() -> Result {
    let zone = Zone::new("example.com")
        .ttl("5m")                               // for the records after this line
        .a("@", [203, 0, 113, 10])
        .cname("www", "example.com")
        .mx("@", 10, "mail.example.com")
        .txt("@", "v=spf1 -all")
        .caa("@", "issue", "letsencrypt.org")
        .srv("_sip._tcp", 10, 5, 5060, "sip.example.com")
        .a("*", [203, 0, 113, 11]);              // any other name

    Server::new().zone(zone).listen("0.0.0.0:53").await   // UDP and TCP
}
```

The name of a record is written from the zone: `"@"` is the zone, `"www"` is `www.example.com`. What a record **points to** is always a full name. There are also `.aaaa`, `.ns`, `.ptr`, `.soa(Soa::new("ns1.example.com", "admin@example.com"))` and `.record(name, data)` for anything else. A mistake in a zone is an error when the server starts, or earlier with `zone.check()?`.

- Aliases are followed inside the zone.
- `*` stands for names that do not exist, by the rules of RFC 4592: with `a("host.deep", ..)`, the name `deep` exists, so `*` does not stand for it or for what is below it.
- `.ns("sub", ..)` hands `sub` and all below it to another server.
- Names the server does not have are refused. It never looks things up for others.

Or answer from anywhere, such as a database. The function is asked for names that no zone has:

```rust,no_run
use ax1s_dns::{Data, Question, Record, Result, Server};

# #[derive(Clone)] struct Db;
# impl Db { async fn text(&self, name: &str) -> Result<Option<String>> { Ok(None) } }
# async fn example(db: Db) -> Result {
Server::new()
    .answer(move |ask: Question| {
        let db = db.clone();
        async move {
            let text = db.text(&ask.name).await?;
            Ok(text.map(|text| vec![Record::new(ask.name, "1m", Data::txt(text))]))
        }
    })
    .listen("0.0.0.0:53")
    .await
# }
```

A list is the answer; an empty list says "the name exists, but not this kind"; `None` and a `not_found` error say "there is no such name"; any other error is logged, and they hear that something broke. `Answer::refused()` is for names that are not yours. To use wildcards and aliases with zones from a database, build the `Zone` and give `zone.answer(&ask.name, ask.kind)`.

`.bind(addr)` takes the address without answering yet, which is handy in tests:

```rust
# #[tokio::main(flavor = "current_thread")] async fn main() -> ax1s_dns::Result {
use ax1s_dns::{Dns, Server, Zone};

let server = Server::new().zone(Zone::new("test").a("@", [127, 0, 0, 1]));
let bound = server.bind("127.0.0.1:0").await?;
let dns = Dns::new([bound.addr()]);
let stop = bound.stopper();
tokio::spawn(bound.run());

assert_eq!(dns.ip("test").await?.len(), 1);
stop.stop();
# Ok(()) }
```

| Server option | Without it | |
| --- | --- | --- |
| `.connections(256)` | 256 | TCP connections open at once; more wait |
| `.idle("10s")` | 10 seconds | How long a connection may be silent |
| `.answer_within("4s")` | 4 seconds | How long your function may take |

At most 1024 UDP questions wait for your function at once; more are dropped, and whoever asked tries again.

## How it stays safe

- Each question has a random id and leaves from a random port. An answer only counts when it comes from the server that was asked, with the same id and question.
- The reader takes any bytes: every length is checked, and names cannot point in circles.
- Over UDP, questions and answers stay under 1232 bytes, which pass nearly every network in one piece. Longer ones go over TCP.

## Limits

- `Dns` asks a server that looks names up for it, as your provider's does. It does not go from the root servers down by itself.
- No DNSSEC, DNS over TLS or DNS over HTTPS: whoever sits between you and the server can read and change answers.
- `Dns::system()` does not read `/etc/hosts` or the `search` list, and not the settings macOS keeps for single domains (VPNs).
- Names in other alphabets must be in their `xn--` form.
- A text is given as one `String`; where its pieces of 255 bytes began is lost, and bytes that are not UTF-8 become `�`.
- The server has no zone transfer, no zone files, no changes to a zone while it runs (use `.answer` for that), and no limit on answers per second for one address. Put a firewall rule in front of a server on the open internet.
- On a computer with several addresses, bind each address and not `0.0.0.0`: an answer may otherwise leave from another address than it was asked on.

## Examples

```sh
cargo run -p ax1s-dns --example lookup -- example.com mx
cargo run -p ax1s-dns --example server
```
