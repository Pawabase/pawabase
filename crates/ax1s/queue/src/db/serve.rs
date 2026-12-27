//! What a database does as a store.

use super::{Database, Job, Whole, words::fill};
use crate::{
    Signal,
    store::{
        Batch, Claim, Counts, Entry, NewJob, Outcome, Pending, Pushed, Settled, State, Store,
        Taken, Wanted, whole,
    },
};
use ax1s_core::{Error, Id, Result};
use ax1s_db::{Sql, Tx, list};
use serde_json::json;
use std::{
    collections::HashSet,
    time::{Duration, SystemTime},
};

fn claims(claims: impl Iterator<Item = Claim>) -> Result<String> {
    let claims: Vec<_> =
        claims.map(|claim| json!({ "id": claim.id, "turn": claim.turn })).collect();
    Ok(serde_json::to_string(&claims)?)
}

pub(super) fn entry(row: Whole) -> Result<Entry> {
    let (id, name, queue, state, payload, place, attempt, tries, error, due) = row;
    let state = match state {
        0 => State::Ready,
        1 => State::Waiting,
        2 => State::Running,
        3 => State::Failed,
        other => return Err(Error::internal(format!("A job has the state {other}."))),
    };
    let priority = i16::try_from(-place).unwrap_or(i16::MAX);
    let due = SystemTime::UNIX_EPOCH + Duration::from_millis(u64::try_from(due).unwrap_or(0));
    Ok(Entry { id, name, queue, state, payload, priority, attempt, tries, error, due })
}

impl Store for Database {
    fn push(&self, jobs: Vec<NewJob>) -> Pending<'_, Vec<Pushed>> {
        Box::pin(self.push_all(jobs))
    }

    fn push_within<'a>(&'a self, tx: &'a Tx, jobs: Vec<NewJob>) -> Pending<'a, Vec<Pushed>> {
        Box::pin(self.push_tx(tx, jobs))
    }

    fn take<'a>(&'a self, wanted: Wanted<'a>) -> Pending<'a, Batch> {
        Box::pin(async move {
            self.upkeep().await?;
            let mut batch = Batch::default();
            for queue in wanted.queues {
                let (room, lease) = (wanted.limit - batch.jobs.len(), whole(wanted.lease));
                if room == 0 {
                    break;
                }
                let (room, names) = (room as i64, list(wanted.names));
                let find: [&super::Given; 3] = [queue, &names, &room];
                let mut jobs: Vec<Job> =
                    self.pick(&self.words.take, &find, &[&lease], |job: &Job| job.0).await?;
                // An update returns its rows in any order.
                jobs.sort_unstable_by_key(|job| (job.7, job.0));
                batch.jobs.extend(jobs.into_iter().map(taken));
            }
            if !batch.jobs.is_empty() {
                // To look again when these leases end.
                self.waking.agenda.note(wanted.lease);
            }
            if batch.jobs.len() < wanted.limit {
                batch.next = Some(self.waking.agenda.next());
            }
            Ok(batch)
        })
    }

    fn settle<'a>(&'a self, ended: &'a [Settled]) -> Pending<'a> {
        Box::pin(async move {
            let done = |settled: &&Settled| settled.outcome == Outcome::Done;
            if ended.iter().any(|settled| done(&settled)) {
                let done = claims(ended.iter().filter(done).map(|settled| settled.claim))?;
                self.db.run(fill(&self.words.done, &[&done])).await?;
            }
            let mut soonest: Option<Duration> = None;
            let rest: Vec<_> = ended
                .iter()
                .filter_map(|Settled { claim, outcome }| {
                    let (goes, wait, back, why) = match outcome {
                        Outcome::Done => return None,
                        Outcome::Failed { error } => (3, None, 0, Some(error)),
                        Outcome::Retry { wait, error } => {
                            (u8::from(!wait.is_zero()), Some(*wait), 0, Some(error))
                        }
                        Outcome::Returned => (0, Some(Duration::ZERO), 1, None),
                    };
                    soonest = soonest.into_iter().chain(wait).min();
                    let wait = wait.map_or(0, whole);
                    let Claim { id, turn } = claim;
                    Some(json!({ "id": id, "turn": turn, "goes": goes, "wait": wait,
                        "back": back, "why": why }))
                })
                .collect();
            if !rest.is_empty() {
                let rest = serde_json::to_string(&rest)?;
                self.db.run(fill(&self.words.change, &[&rest])).await?;
            }
            if let Some(wait) = soonest {
                self.wake_for(wait);
            }
            Ok(())
        })
    }

    fn extend<'a>(&'a self, held: &'a [Claim], lease: Duration) -> Pending<'a, Vec<Claim>> {
        Box::pin(async move {
            let all = claims(held.iter().copied())?;
            let words = &self.words.extend;
            let kept: Vec<(Id, u32)> =
                self.pick(words, &[&all], &[&whole(lease)], |(id, _)| *id).await?;
            let mut kept: HashSet<(Id, u32)> = kept.into_iter().collect();
            if kept.len() < held.len() {
                // Some may only have been locked by someone else at that moment.
                kept.extend(self.db.all::<(Id, u32)>(fill(&self.words.held, &[&all])).await?);
            }
            Ok(held
                .iter()
                .copied()
                .filter(|claim| !kept.contains(&(claim.id, claim.turn)))
                .collect())
        })
    }

    fn find(&self, id: Id) -> Pending<'_, Option<Entry>> {
        let mut sql = Sql::raw(&self.words.entry);
        sql.text("id = ").bind(id);
        Box::pin(async move { Ok(self.entries(sql).await?.pop()) })
    }

    fn failed(&self, before: Option<Id>, limit: usize) -> Pending<'_, Vec<Entry>> {
        let mut sql = Sql::raw(&self.words.entry);
        sql.text("state = 3 and id < ").bind(before.unwrap_or(Id::from_u128(u128::MAX)));
        sql.text(" order by id desc limit ").bind(limit as i64);
        Box::pin(self.entries(sql))
    }

    fn replay(&self, id: Id) -> Pending<'_, bool> {
        Box::pin(async move {
            let mut sql = Sql::raw(&self.words.replay);
            sql.text(" and id = ").bind(id);
            let found = self.db.run(sql).await? > 0;
            self.wake_for(Duration::ZERO);
            Ok(found)
        })
    }

    fn replay_all(&self) -> Pending<'_, u64> {
        Box::pin(async {
            let jobs = self.db.run(Sql::raw(&self.words.replay)).await?;
            self.wake_for(Duration::ZERO);
            Ok(jobs)
        })
    }

    fn forget(&self, id: Id) -> Pending<'_, bool> {
        let mut sql = Sql::raw(self.words.delete());
        sql.text(" where state = 3 and id = ").bind(id);
        Box::pin(async move { Ok(self.db.run(sql).await? > 0) })
    }

    fn cancel(&self, id: Id) -> Pending<'_, bool> {
        let mut sql = Sql::raw(self.words.delete());
        sql.text(" where state < 3 and id = ").bind(id);
        Box::pin(async move { Ok(self.db.run(sql).await? > 0) })
    }

    fn clear(&self) -> Pending<'_, u64> {
        Box::pin(self.db.run(Sql::raw(self.words.delete())))
    }

    fn counts(&self) -> Pending<'_, Counts> {
        Box::pin(async {
            let mut counts = Counts::default();
            for (state, count) in self.db.all::<(i64, u64)>(self.words.counts()).await? {
                match state {
                    0 => counts.ready = count,
                    1 => counts.waiting = count,
                    2 => counts.running = count,
                    _ => counts.failed = count,
                }
            }
            Ok(counts)
        })
    }

    fn signal(&self) -> Signal {
        self.waking.signal.clone()
    }

    fn poll(&self) -> Duration {
        self.waking.agenda.poll
    }
}

fn taken(job: Job) -> Taken {
    let (id, turn, attempt, name, payload, tries, timeout, _) = job;
    let claim = Claim { id, turn };
    let timeout = timeout.map(Duration::from_millis);
    Taken { claim, name: name.into(), payload, attempt, tries, timeout }
}
