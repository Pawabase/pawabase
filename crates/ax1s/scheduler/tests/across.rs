//! Several servers that share one store. Every store has to pass the same tests.

use ax1s_core::{Error, Result};
use ax1s_scheduler::{
    Claims, Handle, IntoClaims, Memory, Run, Scheduler,
    claims::{Answer, Claim, Reply},
};
use std::{
    collections::HashSet,
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::time::sleep;

fn ms(millis: u64) -> Duration {
    Duration::from_millis(millis)
}

type Log = Arc<Mutex<Vec<i64>>>;

/// A server with a job that writes down the time of each run, and that takes a while.
fn server(claims: Arc<dyn Claims>, log: &Log, takes: u64) -> Handle {
    let log = log.clone();
    let work = move |run: Run| {
        log.lock().unwrap().push(run.planned.timestamp_millis());
        async move {
            sleep(ms(takes)).await;
            Ok(())
        }
    };
    Scheduler::new()
        .once_across(claims)
        .lease("300ms")
        .every("100ms", "job", work)
        .start()
        .unwrap()
}

fn runs(handle: &Handle) -> u64 {
    handle.list()[0].runs
}

/// All that a store has to do.
async fn check(claims: impl IntoClaims) {
    let claims = claims.into_claims();
    tokio::join!(rules(&*claims), race(&*claims), together(claims.clone()));
}

/// Times stay taken, leases end, and only the owner has a say.
async fn rules(claims: &dyn Claims) {
    let claim = |time| Claim::new("rules", time, ms(900));
    let first = claim(Some(1000));
    assert_eq!(claims.claim(&first).await.unwrap(), Answer::Yours);
    assert_eq!(
        claims.claim(&claim(Some(1000))).await.unwrap(),
        Answer::Taken
    );
    assert_eq!(
        claims.claim(&claim(Some(2000))).await.unwrap(),
        Answer::Busy
    );
    assert_eq!(claims.claim(&claim(None)).await.unwrap(), Answer::Busy);

    claims.release(&first).await.unwrap();
    assert_eq!(
        claims.claim(&claim(Some(1000))).await.unwrap(),
        Answer::Taken
    );
    // Being busy did not use up the time.
    let second = claim(Some(2000));
    assert_eq!(claims.claim(&second).await.unwrap(), Answer::Yours);

    // An extended lease lives on, and one that is not ends.
    sleep(ms(500)).await;
    assert!(claims.extend(&second).await.unwrap());
    sleep(ms(500)).await;
    assert_eq!(
        claims.claim(&claim(Some(3000))).await.unwrap(),
        Answer::Busy
    );
    sleep(ms(500)).await;
    let third = claim(Some(3000));
    assert_eq!(claims.claim(&third).await.unwrap(), Answer::Yours);

    // The one that was thought dead cannot take it back, or give it away.
    assert!(!claims.extend(&second).await.unwrap());
    claims.release(&second).await.unwrap();
    assert_eq!(claims.claim(&claim(None)).await.unwrap(), Answer::Busy);
    claims.release(&third).await.unwrap();
}

/// Of twenty that ask at the same moment, one gets it.
async fn race(claims: &dyn Claims) {
    let all: Vec<Claim> = (0..20)
        .map(|_| Claim::new("race", Some(7), ms(5000)))
        .collect();
    let answers = futures_util::future::join_all(all.iter().map(|c| claims.claim(c))).await;
    let yours = answers
        .into_iter()
        .filter(|a| matches!(a, Ok(Answer::Yours)))
        .count();
    assert_eq!(yours, 1);
}

/// Two servers run each time once, and never at once, although a run outlives the lease.
async fn together(claims: Arc<dyn Claims>) {
    let log = Log::default();
    let servers = [server(claims.clone(), &log, 10), server(claims, &log, 10)];
    sleep(ms(1000)).await;
    tokio::join!(servers[0].stop(), servers[1].stop());
    let times = log.lock().unwrap().clone();
    let different: HashSet<i64> = times.iter().copied().collect();
    assert_eq!(times.len(), different.len(), "a time ran twice: {times:?}");
    assert!(times.iter().all(|time| time % 100 == 0));
    // Fewer than ten when the machine is busy: what is late is left out, not made up for.
    assert!((2..=11).contains(&times.len()), "{times:?}");
    assert_eq!(runs(&servers[0]) + runs(&servers[1]), times.len() as u64);
}

#[tokio::test(flavor = "multi_thread")]
async fn memory() {
    check(Memory::new()).await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_long_run_holds_the_job_on_all_servers() {
    let (claims, log) = (Memory::new().into_claims(), Log::default());
    // 700 ms of work with a lease of 300 ms.
    let servers = [server(claims.clone(), &log, 700), server(claims, &log, 700)];
    sleep(ms(600)).await;
    assert_eq!(log.lock().unwrap().len(), 1);
    tokio::join!(servers[0].stop(), servers[1].stop());
}

/// A store that is down.
struct Down;

impl Claims for Down {
    fn claim<'a>(&'a self, _: &'a Claim) -> Reply<'a, Answer> {
        Box::pin(async { Err(Error::unavailable("Down.")) })
    }
    fn extend<'a>(&'a self, _: &'a Claim) -> Reply<'a, bool> {
        Box::pin(async { Err(Error::unavailable("Down.")) })
    }
    fn release<'a>(&'a self, _: &'a Claim) -> Reply<'a, ()> {
        Box::pin(async { Err(Error::unavailable("Down.")) })
    }
}

#[tokio::test]
async fn without_the_store_nothing_runs_but_the_scheduler_goes_on() {
    let nothing = || async { Result::Ok(()) };
    let handle = Scheduler::new()
        .once_across(Down)
        .every("20ms", "shared", nothing)
        .once("10ms", "own", nothing)
        .start()
        .unwrap();
    sleep(ms(150)).await;
    let list = handle.list();
    assert_eq!((list[0].runs, list[0].running), (0, false));
    assert!(list[0].next.is_some());
    assert_eq!(list[1].runs, 1, "what is not shared needs no store");
    handle.stop().await;
}

#[cfg(feature = "redis")]
#[tokio::test(flavor = "multi_thread")]
async fn redis() {
    let url = std::env::var("AX1S_REDIS").unwrap_or("redis://127.0.0.1:15502".into());
    let prefix = format!("test:scheduler:{}", ax1s_core::Id::new());
    let claims = ax1s_scheduler::Redis::connect(&url)
        .await
        .unwrap()
        .prefix(&prefix);
    check(claims).await;

    // Every key ends by itself. The test only does not wait for it.
    let mut connection = redis::Client::open(url)
        .unwrap()
        .get_multiplexed_async_connection()
        .await
        .unwrap();
    let pattern = format!("{prefix}:*");
    let keys: Vec<String> = redis::cmd("KEYS")
        .arg(pattern)
        .query_async(&mut connection)
        .await
        .unwrap();
    assert!(!keys.is_empty());
    for key in keys {
        let ttl: i64 = redis::cmd("PTTL")
            .arg(&key)
            .query_async(&mut connection)
            .await
            .unwrap();
        assert!(ttl > 0 || ttl == -2, "{key} never ends");
        let _: i64 = redis::cmd("DEL")
            .arg(&key)
            .query_async(&mut connection)
            .await
            .unwrap();
    }
}

#[cfg(feature = "db")]
async fn database(url: String) {
    use ax1s_db::{Db, Sql};
    let db = Db::connect(url).await.unwrap();
    let table = format!("schedule_{}", ax1s_core::Id::new()).to_lowercase();
    // Every server starts by itself, so each makes the tables if it has to.
    let claims = || ax1s_scheduler::Database::new(&db).table(&table);
    let servers: Vec<_> = (0..8).map(|_| claims()).collect();
    let answers = servers.iter().enumerate().map(|(n, claims)| async move {
        claims
            .claim(&Claim::new(format!("start {n}"), Some(1), ms(5000)))
            .await
            .unwrap()
    });
    let answers = futures_util::future::join_all(answers).await;
    assert_eq!(answers, [Answer::Yours; 8]);

    // Old ones are removed by the next server that comes along.
    let mut old = Claim::new("old", Some(1), ms(1));
    old.remember = ms(1);
    servers[0].claim(&old).await.unwrap();
    sleep(ms(50)).await;
    claims()
        .claim(&Claim::new("new", None, ms(1)))
        .await
        .unwrap();
    for table in [format!("{table}_times"), format!("{table}_leases")] {
        let left = format!("select count(*) from {table} where job = 'old'");
        assert_eq!(db.value::<i64>(Sql::raw(left)).await.unwrap(), 0);
    }

    check(claims()).await;
    db.script(&format!(
        "drop table {table}_times; drop table {table}_leases"
    ))
    .await
    .unwrap();
}

#[cfg(feature = "postgres")]
#[tokio::test(flavor = "multi_thread")]
async fn postgres() {
    let default = "postgres://postgres@127.0.0.1:15501/ax1s";
    database(std::env::var("AX1S_POSTGRES").unwrap_or(default.into())).await;
}

#[cfg(feature = "mysql")]
#[tokio::test(flavor = "multi_thread")]
async fn mysql() {
    let default = "mysql://root@127.0.0.1:15503/ax1s";
    database(std::env::var("AX1S_MYSQL").unwrap_or(default.into())).await;
}

#[cfg(feature = "sqlite")]
#[tokio::test(flavor = "multi_thread")]
async fn sqlite() {
    let folder = std::env::temp_dir().join(format!("ax1s-scheduler-{}", ax1s_core::Id::new()));
    std::fs::create_dir(&folder).unwrap();
    database(format!("sqlite:{}", folder.join("test.db").display())).await;
    std::fs::remove_dir_all(folder).unwrap();
}
