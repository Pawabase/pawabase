//! What the project's plan allows, and what was used of it.
//!
//! Pawabase Cloud tells a project it hosts what its plan is. On your own server nobody does, so
//! nothing here is ever refused; it is counted all the same. Numbers are held in memory and written
//! down every few seconds, so asking whether there is room costs a request nothing.

use std::{
    collections::HashMap,
    sync::atomic::{AtomicI64, Ordering::Relaxed},
};

use arc_swap::ArcSwap;
use ax1s_db::{Executor, sql};
use ax1s_http::Status;
use serde::{Deserialize, Serialize};
use serde_json::json;

use crate::engine::{Error, Result};

/// The setting the plan is kept under.
pub const PLAN: &str = "cloud.plan";

/// What is counted. The first three are counted as they happen, the others are looked up.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Meter {
    Requests,
    /// Bytes sent.
    Traffic,
    /// Messages published on channels, however many people get each.
    Messages,
    /// People who were signed in this month.
    Users,
    /// Bytes of files now.
    Files,
    /// Bytes of the database now.
    Database,
}

use Meter::*;

pub const METERS: [Meter; 6] = [Requests, Traffic, Messages, Users, Files, Database];
const COUNTED: [Meter; 3] = [Requests, Traffic, Messages];

impl Meter {
    /// What Cloud calls the most there may be of it.
    pub fn limit(self) -> &'static str {
        match self {
            Requests => "monthly_request_limit",
            Traffic => "monthly_bandwidth_bytes",
            Messages => "max_realtime_messages_per_month",
            Users => "max_users_per_month",
            Files => "max_storage_bytes",
            Database => "max_database_bytes",
        }
    }

    pub fn key(self) -> &'static str {
        match self {
            Requests => "requests",
            Traffic => "traffic",
            Messages => "messages",
            Users => "users",
            Files => "files",
            Database => "database",
        }
    }

    fn full(self) -> &'static str {
        match self {
            Requests => "This project has used the requests of its plan for this month.",
            Traffic => "This project has used the traffic of its plan for this month.",
            Messages => "This project has used the realtime messages of its plan for this month.",
            Users => "This project has as many active users this month as its plan allows.",
            Files => "This project's files take up all the space of its plan.",
            Database => "This project's database takes up all the space of its plan.",
        }
    }
}

/// A plan, as Cloud tells it.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Plan {
    #[serde(default)]
    pub name: String,
    /// By name. What is not in it has no limit.
    #[serde(default)]
    pub limits: HashMap<String, i64>,
    /// Parts of Pawabase the plan is without.
    #[serde(default)]
    pub without: Vec<String>,
}

#[derive(Default)]
pub struct Allowance {
    plan: ArcSwap<Plan>,
    used: [AtomicI64; 6],
    /// Counted here and not yet written down.
    fresh: [AtomicI64; 3],
}

impl Allowance {
    pub fn plan(&self) -> std::sync::Arc<Plan> {
        self.plan.load_full()
    }

    pub fn set_plan(&self, plan: Plan) {
        self.plan.store(plan.into());
    }

    /// The most there may be of something, when the plan says so.
    pub fn most(&self, limit: &str) -> Option<i64> {
        self.plan.load().limits.get(limit).copied().filter(|most| *most > 0)
    }

    pub fn used(&self, meter: Meter) -> i64 {
        self.used[meter as usize].load(Relaxed)
    }

    pub fn set(&self, meter: Meter, used: i64) {
        self.used[meter as usize].store(used, Relaxed);
    }

    pub fn add(&self, meter: Meter, more: i64) {
        self.used[meter as usize].fetch_add(more, Relaxed);
        if let Some(fresh) = self.fresh.get(meter as usize) {
            fresh.fetch_add(more, Relaxed);
        }
    }

    /// Refuses `more` of something when the plan has no room for it.
    ///
    /// # Errors
    ///
    /// A 402 that says which limit it is.
    pub fn room(&self, meter: Meter, more: i64) -> Result<()> {
        let (used, limit) = (self.used(meter), meter.limit());
        match self.most(limit) {
            Some(most) if used + more > most => Err(full(meter.full(), limit, most, used)),
            _ => Ok(()),
        }
    }

    /// Refuses one more of what is made by hand, such as a bucket, when there are `have` already.
    ///
    /// # Errors
    ///
    /// As [`Allowance::room`].
    pub fn one_more(&self, limit: &str, have: i64, what: &str) -> Result<()> {
        match self.most(limit) {
            Some(most) if have >= most => {
                let said = format!("This project's plan allows {most} {what}.");
                Err(full(&said, limit, most, have))
            }
            _ => Ok(()),
        }
    }

    /// Writes down what was counted here, and reads what all servers of the project counted.
    pub async fn write_down(&self, db: &dyn Executor) -> Result<()> {
        for meter in COUNTED {
            let fresh = &self.fresh[meter as usize];
            let (more, key) = (fresh.swap(0, Relaxed), meter.key());
            let done = db
                .value::<i64>(sql!(
                    "INSERT INTO pb.usage AS u (month, meter, n)
                    VALUES (date_trunc('month', now() AT TIME ZONE 'UTC')::date, {key}, {more})
                    ON CONFLICT (month, meter) DO UPDATE SET n = u.n + excluded.n RETURNING n"
                ))
                .await;
            match done {
                Ok(all) => self.set(meter, all + fresh.load(Relaxed)),
                Err(error) => {
                    fresh.fetch_add(more, Relaxed);
                    return Err(error.into());
                }
            }
        }
        Ok(())
    }
}

fn full(message: &str, limit: &str, most: i64, used: i64) -> Error {
    Error::new(Status::PAYMENT_REQUIRED, "plan_limit", message)
        .details(json!({"limit": limit, "allowed": most, "used": used}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_plan_stops_at_its_amount_and_no_plan_never_does() {
        let allowance = Allowance::default();
        allowance.add(Files, 1 << 40);
        assert!(allowance.room(Files, 1 << 40).is_ok(), "on your own server nothing is refused");

        let limits = HashMap::from([(Files.limit().to_owned(), 100), ("max_buckets".into(), 2)]);
        allowance.set_plan(Plan { limits, ..Default::default() });
        allowance.set(Files, 90);
        assert!(allowance.room(Files, 10).is_ok());
        assert_eq!(allowance.room(Files, 11).unwrap_err().code, "plan_limit");
        assert!(allowance.room(Messages, 1).is_ok(), "the plan says nothing of it");
        assert!(allowance.one_more("max_buckets", 1, "buckets").is_ok());
        assert!(allowance.one_more("max_buckets", 2, "buckets").is_err());
    }
}
