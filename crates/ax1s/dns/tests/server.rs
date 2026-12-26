//! The server, asked by the client and with bytes made by hand.

mod common;

use ax1s_core::{Error, Kind as ErrorKind, Result};
use ax1s_dns::{Answer, Data, Dns, Kind, Question, Record, Server, Zone};
use common::{question, rcode, run, send, with_edns};
use std::time::Duration;
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpStream,
};

fn zone() -> Zone {
    Zone::new("example.com")
        .ttl("5m")
        .a("@", [203, 0, 113, 10])
        .aaaa("@", [0x2001, 0xdb8, 0, 0, 0, 0, 0, 1])
        .cname("www", "example.com")
        .mx("@", 20, "backup.example.com")
        .mx("@", 10, "mail.example.com")
        .txt("@", "v=spf1 -all")
        .txt("_verify", "token-1")
        .caa("@", "issue", "letsencrypt.org")
        .ns("@", "ns1.example.com")
        .srv("_sip._tcp", 10, 5, 5060, "sip.example.com")
        .record(
            "@",
            Data::Other {
                kind: 65,
                bytes: vec![0, 1, 0],
            },
        )
        .txt("long", "x".repeat(3000))
        .txt("host.deep", "x")
        .ns("sub", "ns.sub.example.com")
        .a("ns.sub", [203, 0, 113, 53])
        .a("*", [203, 0, 113, 11])
}

#[tokio::test]
async fn every_lookup_works() {
    let reverse = Zone::new("113.0.203.in-addr.arpa").ptr("10", "example.com");
    let (addr, _) = run(Server::new().zone(zone()).zone(reverse)).await;
    let dns = Dns::new([addr]);

    let ips = dns.ip("example.com").await.unwrap();
    assert_eq!(
        ips,
        [
            "203.0.113.10".parse::<std::net::IpAddr>().unwrap(),
            "2001:db8::1".parse().unwrap()
        ]
    );
    assert_eq!(
        dns.ipv4("WWW.example.com.").await.unwrap(),
        dns.ipv4("example.com").await.unwrap()
    );
    assert_eq!(
        dns.ipv4("any.thing.example.com").await.unwrap()[0].octets(),
        [203, 0, 113, 11]
    );
    let mail: Vec<String> = dns
        .mx("example.com")
        .await
        .unwrap()
        .into_iter()
        .map(|mx| mx.host)
        .collect();
    assert_eq!(mail, ["mail.example.com", "backup.example.com"]);
    assert_eq!(dns.txt("example.com").await.unwrap(), ["v=spf1 -all"]);
    assert_eq!(
        dns.cname("www.example.com").await.unwrap().unwrap(),
        "example.com"
    );
    assert_eq!(dns.cname("example.com").await.unwrap(), None);
    assert_eq!(dns.ns("example.com").await.unwrap(), ["ns1.example.com"]);
    assert_eq!(
        dns.caa("example.com").await.unwrap()[0].value,
        "letsencrypt.org"
    );
    assert_eq!(
        dns.srv("_sip._tcp.example.com").await.unwrap()[0].port,
        5060
    );
    let soa = dns.soa("example.com").await.unwrap().unwrap();
    assert_eq!(
        (soa.server.as_str(), soa.mailbox.as_str()),
        ("ns1.example.com", "hostmaster.example.com")
    );
    assert_eq!(
        dns.ptr([203, 0, 113, 10].into()).await.unwrap(),
        ["example.com"]
    );
    let raw = dns.lookup("example.com", Kind::Other(65)).await.unwrap();
    assert_eq!(
        raw[0].data,
        Data::Other {
            kind: 65,
            bytes: vec![0, 1, 0]
        }
    );
    assert_eq!(raw[0].ttl, Duration::from_secs(300));

    assert!(dns.has_txt("_verify.example.com", "token-1").await.unwrap());
    assert!(!dns.has_txt("_verify.example.com", "token").await.unwrap());
    // Nothing of this kind, and no such name: both are an empty list.
    assert!(dns.mx("_verify.example.com").await.unwrap().is_empty());
    assert!(dns.txt("no.deep.example.com").await.unwrap().is_empty());
}

#[tokio::test]
async fn an_answer_that_is_too_long_comes_over_tcp() {
    let (addr, _) = run(Server::new().zone(zone())).await;
    let texts = Dns::new([addr]).txt("long.example.com").await.unwrap();
    assert_eq!(texts, ["x".repeat(3000)]);

    let plain = question(1, "long.example.com", 16);
    let cut = send(addr, &plain).await.unwrap();
    assert!(cut.len() <= 512 && cut[2] & 2 != 0 && rcode(&cut) == 0);
    // However much the client says it takes, we stay with what passes in one piece.
    let cut = send(addr, &with_edns(plain, 60_000, 0)).await.unwrap();
    assert!(cut.len() <= 1232 && cut[2] & 2 != 0);
}

#[tokio::test]
async fn the_size_the_client_takes_counts() {
    let zone = (0..40).fold(Zone::new("a.test"), |zone, i| zone.a("@", [10, 0, 0, i]));
    let (addr, _) = run(Server::new().zone(zone)).await;
    let plain = question(1, "a.test", 1);
    let small = send(addr, &plain).await.unwrap();
    assert!(small.len() <= 512 && small[2] & 2 != 0);
    let whole = send(addr, &with_edns(plain, 1232, 0)).await.unwrap();
    assert!(whole.len() > 512 && whole[2] & 2 == 0);
    assert_eq!((whole[7], whole[11]), (40, 1));
}

#[tokio::test]
async fn headers_say_what_is_what() {
    let (addr, _) = run(Server::new().zone(zone())).await;
    let ask = async |name: &str, kind| send(addr, &question(9, name, kind)).await.unwrap();

    // Capitals come back as they were sent, or clients that check them would not believe us.
    let found = ask("eXample.com", 1).await;
    assert_eq!(
        (&found[..2], &found[13..20]),
        (&[0, 9][..], &b"eXample"[..])
    );
    // An answer, with authority, and we do not look things up for others.
    assert_eq!((found[2] & 0x84, found[3] & 0x80), (0x84, 0));

    let missing = ask("no.deep.example.com", 1).await;
    assert_eq!((rcode(&missing), missing[7], missing[9]), (3, 0, 1));
    let nothing = ask("deep.example.com", 1).await;
    assert_eq!((rcode(&nothing), nothing[7], nothing[9]), (0, 0, 1));

    let handed_over = ask("x.sub.example.com", 1).await;
    assert_eq!((handed_over[2] & 4, handed_over[7]), (0, 0));
    assert_eq!((handed_over[9], handed_over[11]), (1, 1));

    // Not ours, a copy of the zone, and another class.
    assert_eq!(rcode(&ask("example.org", 1).await), 5);
    assert_eq!(rcode(&ask("example.com", 252).await), 5);
    let mut chaos = question(1, "example.com", 16);
    *chaos.last_mut().unwrap() = 3;
    assert_eq!(rcode(&send(addr, &chaos).await.unwrap()), 5);
}

#[tokio::test]
async fn strange_messages_do_no_harm() {
    let (addr, _) = run(Server::new().zone(zone())).await;
    let good = question(1, "example.com", 1);
    let change = |at: usize, byte: u8| {
        let mut bytes = good.clone();
        bytes[at] = byte;
        bytes
    };
    let (answer, short) = (change(2, 0x81), &good[..11]);
    let (silent, too_short) = tokio::join!(send(addr, &answer), send(addr, short));
    assert!(silent.is_none() && too_short.is_none());
    assert_eq!(rcode(&send(addr, &change(2, 0x28)).await.unwrap()), 4);
    assert_eq!(rcode(&send(addr, &change(5, 2)).await.unwrap()), 1);
    assert_eq!(rcode(&send(addr, &change(5, 0)).await.unwrap()), 1);
    assert_eq!(rcode(&send(addr, &change(12, 0xc0)).await.unwrap()), 1);
    // A newer EDNS than there is: 16, of which the upper part is in the last record.
    let newer = send(addr, &with_edns(good.clone(), 1232, 1)).await.unwrap();
    assert_eq!((rcode(&newer), newer[newer.len() - 6]), (0, 1));
    assert_eq!(rcode(&send(addr, &good).await.unwrap()), 0);
}

async fn find(ask: Question) -> Result<Option<Vec<Record>>> {
    match ask.name.as_str() {
        "ada.people.test" if ask.kind == Kind::Txt => {
            Ok(Some(vec![Record::new(ask.name, "1m", Data::txt("hello"))]))
        }
        "ada.people.test" => Ok(Some(vec![])),
        "slow.people.test" => std::future::pending().await,
        "panic.people.test" => panic!("on purpose"),
        "broken.people.test" => Err(Error::internal("no database")),
        "badrecord.people.test" => Ok(Some(vec![Record::new("a b", "1m", Data::txt(""))])),
        _ => Ok(None),
    }
}

#[tokio::test]
async fn a_function_answers_what_no_zone_has() {
    let server = Server::new()
        .zone(zone())
        .answer(find)
        .answer_within("100ms");
    let (addr, _) = run(server).await;
    let dns = Dns::new([addr]).retries(0);
    assert_eq!(dns.txt("Ada.people.test").await.unwrap(), ["hello"]);
    assert!(dns.mx("ada.people.test").await.unwrap().is_empty());
    assert!(dns.mx("bob.people.test").await.unwrap().is_empty());
    assert_eq!(dns.txt("example.com").await.unwrap().len(), 1);
    for name in ["slow", "panic", "broken", "badrecord"] {
        let error = dns.txt(&format!("{name}.people.test")).await.unwrap_err();
        assert_eq!(error.kind(), ErrorKind::Unavailable, "{name}");
    }

    let (addr, _) = run(Server::new().answer(async |_: Question| Answer::refused())).await;
    assert_eq!(
        rcode(&send(addr, &question(1, "a.test", 1)).await.unwrap()),
        5
    );
}

#[tokio::test]
async fn tcp_takes_many_questions_and_lets_go_of_idle_ones() {
    let (addr, _) = run(Server::new().zone(zone()).connections(1).idle("200ms")).await;
    let ask = async |stream: &mut TcpStream, id| {
        let bytes = question(id, "example.com", 1);
        stream.write_u16(bytes.len() as u16).await.unwrap();
        stream.write_all(&bytes).await.unwrap();
        let mut answer = vec![0; usize::from(stream.read_u16().await.unwrap())];
        stream.read_exact(&mut answer).await.unwrap();
        assert_eq!((answer[1], rcode(&answer)), (id as u8, 0));
    };
    let mut first = TcpStream::connect(addr).await.unwrap();
    ask(&mut first, 1).await;
    ask(&mut first, 2).await;
    // The only place is taken, until the first has said nothing for a while.
    let mut second = TcpStream::connect(addr).await.unwrap();
    ask(&mut second, 3).await;
    assert_eq!(first.read(&mut [0]).await.unwrap(), 0);
}

#[tokio::test]
async fn it_stops_and_tells_mistakes_at_the_start() {
    let bound = Server::new()
        .zone(zone())
        .bind("127.0.0.1:0")
        .await
        .unwrap();
    let (addr, stop) = (bound.addr(), bound.stopper());
    let running = tokio::spawn(bound.run());
    let taken = Server::new().bind(addr).await.err().unwrap();
    assert_eq!(taken.kind(), ErrorKind::Unavailable);
    stop.stop();
    running.await.unwrap().unwrap();
    assert!(Server::new().bind(addr).await.is_ok());

    let twice = Server::new()
        .zone(zone())
        .zone(zone())
        .bind("127.0.0.1:0")
        .await;
    assert_eq!(twice.err().unwrap().kind(), ErrorKind::Invalid);
    let wrong = Server::new()
        .zone(Zone::new("a b"))
        .bind("127.0.0.1:0")
        .await;
    assert_eq!(wrong.err().unwrap().kind(), ErrorKind::Invalid);
}
