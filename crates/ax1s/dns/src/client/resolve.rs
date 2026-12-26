//! From a name to its records: which server to ask, and where aliases lead.

use super::{Dns, transport::exchange};
use crate::{
    Data, Kind, Record, Result,
    wire::{Message, flags, rcode},
};
use ax1s_core::{Error, Kind as ErrorKind};
use std::{net::SocketAddr, time::Duration};

/// How many aliases may follow each other.
const MOST_ALIASES: usize = 16;

/// Records, and how long they may be kept.
pub(super) struct Found {
    pub records: Vec<Record>,
    pub keep: Duration,
}

/// Where an answer leads.
enum Lead {
    Found(Found),
    /// The answer stops at an alias for this name.
    To {
        name: String,
        keep: Duration,
    },
}

impl Dns {
    /// The records of a clean name, asked for now.
    pub(super) async fn resolve(&self, name: &str, kind: Kind) -> Result<Found> {
        let mut name = name.to_owned();
        let mut most = Duration::MAX;
        for _ in 0..MOST_ALIASES {
            let answer = self.ask(&name, kind).await?;
            match follow(answer, &name, kind)? {
                Lead::Found(found) => {
                    return Ok(Found {
                        keep: found.keep.min(most),
                        ..found
                    });
                }
                Lead::To { name: next, keep } => {
                    most = most.min(keep);
                    name = next;
                }
            }
        }
        Err(endless(&name))
    }

    /// Asks each server in turn, and all of them again.
    async fn ask(&self, name: &str, kind: Kind) -> Result<Message> {
        let mut failure: Option<Error> = None;
        for _ in 0..=self.retries {
            for server in self.servers.iter() {
                match self.ask_one(*server, name, kind).await {
                    Ok(answer) => return Ok(answer),
                    // What a server said tells more than that another one was silent.
                    Err(error) => match &failure {
                        Some(first) if first.kind() != ErrorKind::Timeout => {}
                        _ => failure = Some(error),
                    },
                }
            }
        }
        Err(failure.unwrap_or_else(|| Error::unavailable("There are no DNS servers to ask.")))
    }

    async fn ask_one(&self, server: SocketAddr, name: &str, kind: Kind) -> Result<Message> {
        let ask = async |edns| {
            tokio::time::timeout(self.timeout, exchange(server, name, kind, edns))
                .await
                .map_err(|_| {
                    Error::timeout(format!("The DNS server {server} did not answer in time."))
                })?
        };
        let mut answer = ask(true).await?;
        if matches!(answer.rcode(), rcode::BAD_FORMAT | rcode::NOT_IMPLEMENTED) {
            // Servers from before EDNS.
            answer = ask(false).await?;
        }
        let why = match answer.rcode() {
            rcode::OK | rcode::NO_SUCH_NAME if !is_referral(&answer) => return Ok(answer),
            rcode::OK | rcode::NO_SUCH_NAME => "it does not look names up for others",
            rcode::BAD_FORMAT => "it did not understand the question",
            rcode::FAILED => "SERVFAIL",
            rcode::REFUSED => "REFUSED",
            _ => "it gave an unknown error",
        };
        Err(Error::unavailable(format!(
            "{server} could not look up {name}: {why}."
        )))
    }
}

/// Whether the server only names other servers to ask.
fn is_referral(answer: &Message) -> bool {
    !answer.header.has(flags::RECURSES)
        && !answer.header.has(flags::AUTHORITY)
        && answer.answers.is_empty()
        && answer
            .authority
            .iter()
            .any(|record| record.kind() == Kind::Ns)
}

/// Goes from the name, over its aliases, to the records. Records of other names do not count.
fn follow(mut answer: Message, asked: &str, kind: Kind) -> Result<Lead> {
    let mut name = asked.to_owned();
    let mut keep = Duration::MAX;
    for _ in 0..MOST_ALIASES {
        let wanted =
            |record: &Record| record.name == name && (record.kind() == kind || kind == Kind::ANY);
        if answer.answers.iter().any(wanted) {
            answer.answers.retain(wanted);
            let keep = answer
                .answers
                .iter()
                .map(|record| record.ttl)
                .fold(keep, Duration::min);
            return Ok(Lead::Found(Found {
                records: answer.answers,
                keep,
            }));
        }
        let alias = answer.answers.iter().find_map(|record| match &record.data {
            Data::Cname(target) if record.name == name => Some((target.clone(), record.ttl)),
            _ => None,
        });
        let Some((target, ttl)) = alias else {
            return Ok(nothing(&answer, asked, name, keep));
        };
        name = target;
        keep = keep.min(ttl);
    }
    Err(endless(asked))
}

/// There are no records at the end: because there are none, or because the server stopped there.
fn nothing(answer: &Message, asked: &str, name: String, keep: Duration) -> Lead {
    let soa = answer
        .authority
        .iter()
        .find_map(|record| match &record.data {
            Data::Soa(soa) => Some(soa.negative_ttl.min(record.ttl)),
            _ => None,
        });
    let is_final = name == asked
        || soa.is_some()
        || answer.header.has(flags::RECURSES)
        || answer.rcode() == rcode::NO_SUCH_NAME;
    if !is_final {
        return Lead::To { name, keep };
    }
    // Without a SOA nobody said how long this holds (RFC 2308).
    Lead::Found(Found {
        records: Vec::new(),
        keep: soa.map_or(Duration::ZERO, |ttl| ttl.min(keep)),
    })
}

fn endless(name: &str) -> Error {
    Error::unavailable(format!("{name} is an alias that never ends."))
}
