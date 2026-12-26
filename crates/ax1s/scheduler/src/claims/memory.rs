//! Claims within one program.

use super::{Answer, Claim, Claims, Reply};
use parking_lot::Mutex;
use std::{
    collections::HashMap,
    sync::Arc,
    time::{Duration, Instant},
};

/// Claims within one program: for tests, and for several schedulers side by side.
///
/// Clones share the same claims.
#[derive(Debug, Clone, Default)]
pub struct Memory(Arc<Mutex<State>>);

#[derive(Debug, Default)]
struct State {
    /// Until when each time is remembered.
    times: HashMap<(String, i64), Instant>,
    /// Who holds each job, and until when.
    leases: HashMap<String, (String, Instant)>,
    cleaned: Option<Instant>,
}

impl Memory {
    /// Nothing is claimed yet.
    pub fn new() -> Self {
        Self::default()
    }
}

impl State {
    fn claim(&mut self, claim: &Claim) -> Answer {
        let now = Instant::now();
        if self
            .cleaned
            .is_none_or(|last| now - last > Duration::from_secs(10))
        {
            self.times.retain(|_, until| *until > now);
            self.leases.retain(|_, (_, until)| *until > now);
            self.cleaned = Some(now);
        }
        let time = claim.time.map(|time| (claim.job.clone(), time));
        if time
            .as_ref()
            .and_then(|time| self.times.get(time))
            .is_some_and(|until| *until > now)
        {
            return Answer::Taken;
        }
        if self
            .leases
            .get(&claim.job)
            .is_some_and(|(_, until)| *until > now)
        {
            return Answer::Busy;
        }
        self.times
            .extend(time.map(|time| (time, now + claim.remember)));
        self.leases
            .insert(claim.job.clone(), (claim.owner.clone(), now + claim.lease));
        Answer::Yours
    }

    fn extend(&mut self, claim: &Claim) -> bool {
        let until = Instant::now() + claim.lease;
        let lease = self.leases.entry(claim.job.clone());
        let (owner, end) = lease.or_insert_with(|| (claim.owner.clone(), until));
        let ours = *owner == claim.owner;
        if ours {
            *end = until;
        }
        ours
    }
}

impl Claims for Memory {
    fn claim<'a>(&'a self, claim: &'a Claim) -> Reply<'a, Answer> {
        Box::pin(async { Ok(self.0.lock().claim(claim)) })
    }

    fn extend<'a>(&'a self, claim: &'a Claim) -> Reply<'a, bool> {
        Box::pin(async { Ok(self.0.lock().extend(claim)) })
    }

    fn release<'a>(&'a self, claim: &'a Claim) -> Reply<'a, ()> {
        Box::pin(async {
            let leases = &mut self.0.lock().leases;
            if leases
                .get(&claim.job)
                .is_some_and(|(owner, _)| *owner == claim.owner)
            {
                leases.remove(&claim.job);
            }
            Ok(())
        })
    }
}
