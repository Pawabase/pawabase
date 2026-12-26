//! From the bytes of a question to the bytes of its answer.

use super::{Answer, Limits, Question};
use crate::{
    Error, Kind, Result, Zone, name,
    wire::{
        Edns, HEADER, Header, IN, Message, Reader, SMALL_UDP_SIZE, UDP_SIZE, Writer, flags,
        question_length, rcode,
    },
};
use std::{collections::HashMap, net::SocketAddr, pin::Pin, sync::Arc};
use tokio::{task::JoinSet, time::timeout};

/// The function that answers for names outside of the zones.
pub(super) type Handler =
    Arc<dyn Fn(Question) -> Pin<Box<dyn Future<Output = Answer> + Send>> + Send + Sync>;

/// A class that stands for all classes.
const ANY_CLASS: u16 = 255;

/// What every question needs.
pub(super) struct Shared {
    zones: HashMap<String, Zone>,
    handler: Option<Handler>,
    pub limits: Limits,
}

/// How a question came in, which decides how large its answer may be.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum Over {
    Udp,
    Tcp,
}

/// What to do with a message.
pub(super) enum Step {
    /// Say nothing: it was no question.
    Ignore,
    Send(Vec<u8>),
    /// The function has to say it.
    Ask(Pending),
}

/// A question that waits for the function.
pub(super) struct Pending {
    question: Question,
    head: Head,
}

/// What an answer takes over from its question.
struct Head {
    id: u16,
    flags: u16,
    /// The bytes of the question, as they came.
    question: Vec<u8>,
    edns: Option<Edns>,
    limit: usize,
}

impl Shared {
    pub fn new(zones: Vec<Zone>, handler: Option<Handler>, limits: Limits) -> Result<Self> {
        let mut by_name = HashMap::new();
        for zone in zones {
            let zone = zone.check()?;
            if let Some(twice) = by_name.insert(zone.name().to_owned(), zone) {
                return Err(Error::invalid(format!(
                    "The zone {} is there twice.",
                    twice.name()
                )));
            }
        }
        Ok(Self {
            zones: by_name,
            handler,
            limits,
        })
    }

    /// Answers at once when a zone has the name.
    pub fn start(&self, bytes: &[u8], from: SocketAddr, over: Over) -> Step {
        let Ok(header) = Header::read(&mut Reader::new(bytes)) else {
            return Step::Ignore;
        };
        if header.has(flags::ANSWER) {
            // Two servers must never keep answering each other.
            return Step::Ignore;
        }
        let mut head = Head {
            id: header.id,
            flags: header.flags & (flags::OPCODE | flags::RECURSE),
            question: Vec::new(),
            edns: None,
            limit: usize::from(if over == Over::Tcp {
                u16::MAX
            } else {
                SMALL_UDP_SIZE
            }),
        };
        if header.has(flags::OPCODE) {
            return Step::Send(head.say(rcode::NOT_IMPLEMENTED));
        }
        let (Ok(message), Ok(length)) = (Message::read(bytes), question_length(bytes)) else {
            return Step::Send(head.say(rcode::BAD_FORMAT));
        };
        let Some(asked) = message.question else {
            return Step::Send(head.say(rcode::BAD_FORMAT));
        };
        head.question = bytes
            .get(HEADER..HEADER + length)
            .unwrap_or_default()
            .to_vec();
        if let Some(edns) = message.edns {
            head.edns = Some(Edns {
                flags: edns.flags & Edns::SIGNED,
                ..Edns::new()
            });
            if over == Over::Udp {
                head.limit = usize::from(edns.size.clamp(SMALL_UDP_SIZE, UDP_SIZE));
            }
            if edns.version > 0 {
                return Step::Send(head.say(rcode::BAD_VERSION));
            }
        }
        let is_ours = matches!(asked.class, IN | ANY_CLASS);
        if !is_ours || asked.kind.is_transfer() || asked.kind == Kind::OPT {
            return Step::Send(head.say(rcode::REFUSED));
        }
        let zone = name::upwards(&asked.name).find_map(|above| self.zones.get(above));
        if let Some(zone) = zone {
            return Step::Send(head.answer(&zone.find(asked.name, asked.kind)));
        }
        if self.handler.is_none() {
            return Step::Send(head.say(rcode::REFUSED));
        }
        let question = Question {
            name: asked.name,
            kind: asked.kind,
            from,
        };
        Step::Ask(Pending { question, head })
    }

    /// Asks the function. When it panics or takes too long, the answer is "something broke".
    pub async fn finish(&self, pending: Pending) -> Vec<u8> {
        let Some(handler) = &self.handler else {
            return pending.head.say(rcode::REFUSED);
        };
        // A task of its own catches a panic, and is stopped when this set is dropped.
        let mut task = JoinSet::new();
        task.spawn(handler(pending.question.clone()));
        let Question { name, kind, .. } = &pending.question;
        let answer = match timeout(self.limits.answer_within, task.join_next()).await {
            Ok(Some(Ok(answer))) => answer,
            Ok(_) => {
                tracing::error!(name, %kind, "the function that answers DNS questions panicked");
                Answer::failed()
            }
            Err(_) => {
                tracing::warn!(name, %kind, "a DNS answer took too long");
                Answer::failed()
            }
        };
        pending.head.answer(&answer)
    }
}

impl Head {
    /// An answer with only a result.
    fn say(&self, rcode: u16) -> Vec<u8> {
        self.write(rcode, false, None).unwrap_or_default()
    }

    fn answer(&self, answer: &Answer) -> Vec<u8> {
        self.write(answer.rcode, answer.is_ours, Some(answer))
            .unwrap_or_else(|error| {
                tracing::error!(?error, "a DNS record cannot be sent");
                self.say(rcode::FAILED)
            })
    }

    fn write(&self, rcode: u16, is_ours: bool, answer: Option<&Answer>) -> Result<Vec<u8>> {
        let mut writer = Writer::new(self.limit);
        writer.question(&self.question);
        if self.edns.is_some() {
            writer.reserve(Edns::SIZE);
        }
        let mut counts = [u16::from(!self.question.is_empty()), 0, 0, 0];
        let mut cut = false;
        if let Some(answer) = answer {
            let sections = [&answer.records, &answer.authority, &answer.additional];
            'all: for (section, records) in sections.into_iter().enumerate() {
                for record in records {
                    if !writer.record(record)? {
                        // Addresses that are only there to help may be left out.
                        cut = section < 2;
                        break 'all;
                    }
                    counts[section + 1] += 1;
                }
            }
        }
        if let Some(edns) = self.edns {
            Edns {
                rcode: (rcode >> 4) as u8,
                ..edns
            }
            .write(&mut writer);
            counts[3] += 1;
        }
        let mut flags = self.flags | flags::ANSWER | rcode & 15;
        flags |= if is_ours { flags::AUTHORITY } else { 0 };
        flags |= if cut { flags::CUT } else { 0 };
        Ok(writer.finish(self.id, flags, counts))
    }
}
