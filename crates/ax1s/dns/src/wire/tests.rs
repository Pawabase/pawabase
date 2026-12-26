use super::*;
use crate::{Caa, Data, Kind, Record, Soa, Srv};
use std::time::Duration;

fn every_kind() -> Vec<Record> {
    let long = "ä".repeat(150);
    let data = [
        Data::A([192, 0, 2, 1].into()),
        Data::Aaaa("2001:db8::1".parse().unwrap()),
        Data::cname("www.example.com"),
        Data::mx(10, "mail.example.com"),
        Data::txt("v=spf1 -all"),
        Data::txt(""),
        Data::txt(long),
        Data::Ns("ns1.example.com".into()),
        Data::Soa(Soa::new("ns1.example.com", "a.b@example.com")),
        Data::Caa(Caa {
            critical: true,
            tag: "issue".into(),
            value: "letsencrypt.org".into(),
        }),
        Data::Srv(Srv {
            priority: 1,
            weight: 2,
            port: 443,
            target: "www.example.com".into(),
        }),
        Data::Ptr("example.com".into()),
        Data::Other {
            kind: 65,
            bytes: vec![0, 1, 2, 255],
        },
    ];
    data.into_iter()
        .map(|data| Record::new("a.example.com", "5m", data))
        .collect()
}

fn write(records: &[Record], limit: usize) -> (Vec<u8>, usize) {
    let mut writer = Writer::new(limit);
    let count = records
        .iter()
        .take_while(|record| writer.record(record).unwrap_or(false))
        .count();
    (
        writer.finish(7, flags::ANSWER, [0, count as u16, 0, 0]),
        count,
    )
}

#[test]
fn every_kind_comes_back_as_it_was() {
    let records = every_kind();
    let (bytes, _) = write(&records, 65_535);
    let message = Message::read(&bytes).unwrap();
    assert_eq!(message.answers, records);
    assert_eq!(message.header.id, 7);
}

#[test]
fn names_are_written_once() {
    let record = Record::new("a.example.com", "5m", Data::mx(1, "mail.a.example.com"));
    let (bytes, _) = write(&[record.clone(), record], 512);
    // 15 bytes of name, 10 fixed, 2 + 5 + 2 of data; then pointers only: 2 + 10 + 2 + 2.
    assert_eq!(bytes.len(), HEADER + (15 + 10 + 9) + 16);
}

#[test]
fn a_record_that_does_not_fit_leaves_nothing_behind() {
    let mut writer = Writer::new(60);
    let large = Record::new("big.example.com", "5m", Data::txt("x".repeat(200)));
    let small = Record::new("big.example.com", "5m", Data::A([1, 2, 3, 4].into()));
    assert!(!writer.record(&large).unwrap());
    assert!(
        writer
            .record(&Record::new("a b", "5m", Data::txt("")))
            .is_err()
    );
    assert!(writer.record(&small).unwrap());
    let bytes = writer.finish(1, 0, [0, 1, 0, 0]);
    assert_eq!(Message::read(&bytes).unwrap().answers, [small]);
}

#[test]
fn pointers_cannot_go_round_or_forward() {
    let read = |tail: &[u8]| {
        let mut bytes = vec![0; HEADER];
        bytes.extend_from_slice(tail);
        let mut reader = Reader::new(&bytes);
        reader.take(HEADER).unwrap();
        reader.name()
    };
    assert_eq!(read(&[1, b'A', 0]), Ok("a".into()));
    assert_eq!(read(&[0]), Ok(".".into()));
    // At itself, at a label before it, forward, into the header, and past the end.
    for bytes in [
        &[0xc0, 12][..],
        &[1, b'a', 0xc0, 12],
        &[0xc0, 14, 0],
        &[0xc0, 0],
        &[0xc0],
        &[5, b'a'],
        &[1, b'a'],
        &[0x41, b'a', 0],
        &[],
    ] {
        assert_eq!(read(bytes), Err(Broken), "{bytes:?}");
    }
    // 127 labels of one letter are the longest name; one more is too many.
    let longest = [[1, b'a']; 127].concat();
    assert!(read(&[&longest[..], &[0]].concat()).is_ok());
    assert_eq!(read(&[&longest[..], &[1, b'a', 0]].concat()), Err(Broken));
}

#[test]
fn a_time_with_the_highest_bit_is_none() {
    let (mut bytes, _) = write(&[Record::new(".", "5m", Data::txt("x"))], 512);
    bytes[HEADER + 5] = 0x80;
    assert_eq!(
        Message::read(&bytes).unwrap().answers[0].ttl,
        Duration::ZERO
    );
}

/// Pure noise, and real messages with some bytes changed or cut off.
#[test]
fn any_bytes_can_be_read() {
    let mut random = fastrand::Rng::with_seed(53);
    let query = Message::query(1, "www.example.com", Kind::A, true).unwrap();
    let good = [
        write(&every_kind(), 65_535).0,
        write(&every_kind()[..5], 512).0,
        query,
    ];
    let mut understood = 0;
    for round in 0..200_000 {
        let bytes = if round % 3 == 0 {
            let mut noise = vec![0; random.usize(0..80)];
            random.fill(&mut noise);
            if let Some(counts) = noise.get_mut(4..12) {
                counts.copy_from_slice(&[0, 1, 0, 2, 0, 0, 0, 1]);
            }
            noise
        } else {
            let mut bytes = good[random.usize(0..good.len())].clone();
            for _ in 0..random.usize(1..6) {
                let at = random.usize(0..bytes.len());
                bytes[at] = if random.bool() { random.u8(..) } else { 0xc0 };
            }
            if random.u8(0..4) == 0 {
                bytes.truncate(random.usize(0..=bytes.len()));
            }
            bytes
        };
        let _ = question_length(&bytes);
        if let Ok(message) = Message::read(&bytes) {
            understood += 1;
            if round % 8 != 0 {
                continue;
            }
            // Whatever was read can be written again, and then reads the same.
            let (again, count) = write(&message.answers, 65_535);
            assert_eq!(
                Message::read(&again).unwrap().answers,
                message.answers[..count]
            );
        }
    }
    assert!(understood > 10_000, "{understood}");
}
