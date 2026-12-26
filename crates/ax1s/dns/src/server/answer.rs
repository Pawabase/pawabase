//! What is asked of a server, and what it says.

use crate::{Kind, Record, Result, wire::rcode};
use ax1s_core::Kind as ErrorKind;
use std::net::SocketAddr;

/// What someone asks.
#[derive(Debug, Clone, PartialEq, Eq)]
#[non_exhaustive]
pub struct Question {
    /// The name, in lower case and without a dot at the end.
    pub name: String,
    /// The kind of record.
    pub kind: Kind,
    /// Who asks. Mostly this is the server of a provider and not the person, and over UDP it can
    /// be made up.
    pub from: SocketAddr,
}

/// What a server says.
///
/// ```
/// use ax1s_dns::{Answer, Data, Record};
/// let found = Answer::of([Record::new("example.com", "5m", Data::txt("hello"))]);
/// let missing = Answer::missing();
/// ```
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Answer {
    pub(super) rcode: u16,
    pub(super) is_ours: bool,
    pub(super) records: Vec<Record>,
    pub(super) authority: Vec<Record>,
    pub(super) additional: Vec<Record>,
}

impl Answer {
    fn new(rcode: u16, is_ours: bool, records: Vec<Record>) -> Self {
        Self {
            rcode,
            is_ours,
            records,
            authority: Vec::new(),
            additional: Vec::new(),
        }
    }

    /// These records. None at all means: the name exists, but has nothing of this kind.
    pub fn of(records: impl IntoIterator<Item = Record>) -> Self {
        Self::new(rcode::OK, true, records.into_iter().collect())
    }

    /// There is no such name, whatever the kind.
    pub fn missing() -> Self {
        Self::no_such_name(Vec::new())
    }

    /// We do not answer for this name.
    pub fn refused() -> Self {
        Self::new(rcode::REFUSED, false, Vec::new())
    }

    /// Something broke here; they should ask another server.
    pub fn failed() -> Self {
        Self::new(rcode::FAILED, false, Vec::new())
    }

    /// Adds the SOA record of the zone. Without it, others do not remember that there was nothing.
    pub fn soa(mut self, soa: Record) -> Self {
        self.authority.push(soa);
        self
    }

    /// The records in it.
    pub fn records(&self) -> &[Record] {
        &self.records
    }

    /// Whether it says that there is no such name.
    pub fn is_no_such_name(&self) -> bool {
        self.rcode == rcode::NO_SUCH_NAME
    }

    /// Whether it says that we do not answer for this name.
    pub fn is_refused(&self) -> bool {
        self.rcode == rcode::REFUSED
    }

    /// Whether it says that something broke.
    pub fn is_failed(&self) -> bool {
        self.rcode == rcode::FAILED
    }

    pub(crate) fn ours(records: Vec<Record>) -> Self {
        Self::new(rcode::OK, true, records)
    }

    /// The aliases that were followed, to a name that does not exist.
    pub(crate) fn no_such_name(aliases: Vec<Record>) -> Self {
        Self::new(rcode::NO_SUCH_NAME, true, aliases)
    }

    pub(crate) fn referral(servers: Vec<Record>, addresses: Vec<Record>) -> Self {
        let empty = Self::new(rcode::OK, false, Vec::new());
        Self {
            authority: servers,
            additional: addresses,
            ..empty
        }
    }
}

/// What the function of [`Server::answer`](crate::Server::answer) may give.
///
/// - A list of records, or one record. An empty list says: the name exists, but not this kind.
/// - `Option`: `None` says that there is no such name.
/// - `Result`: a `not_found` error says so too. Any other error is logged, and they are told that
///   something broke.
/// - An [`Answer`], for everything else.
pub trait IntoAnswer {
    /// The answer.
    fn into_answer(self) -> Answer;
}

impl IntoAnswer for Answer {
    fn into_answer(self) -> Answer {
        self
    }
}

impl IntoAnswer for Record {
    fn into_answer(self) -> Answer {
        Answer::ours(vec![self])
    }
}

impl IntoAnswer for Vec<Record> {
    fn into_answer(self) -> Answer {
        Answer::ours(self)
    }
}

impl<T: IntoAnswer> IntoAnswer for Option<T> {
    fn into_answer(self) -> Answer {
        self.map_or_else(Answer::missing, T::into_answer)
    }
}

impl<T: IntoAnswer> IntoAnswer for Result<T> {
    fn into_answer(self) -> Answer {
        self.map(T::into_answer).unwrap_or_else(|error| {
            if error.kind() == ErrorKind::NotFound {
                return Answer::missing();
            }
            tracing::error!(?error, "a DNS question could not be answered");
            Answer::failed()
        })
    }
}
