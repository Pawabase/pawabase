//! What a scheduler does on its own.

use ax1s_core::{Error, Result};
use ax1s_scheduler::{Handle, JobState, Run, Scheduler};
use std::{
    sync::{
        Arc,
        atomic::{AtomicU32, Ordering::SeqCst},
    },
    time::{Duration, Instant},
};
use tokio::time::sleep;

fn ms(millis: u64) -> Duration {
    Duration::from_millis(millis)
}

async fn nothing() -> Result {
    Ok(())
}

fn state(handle: &Handle, name: &str) -> JobState {
    handle
        .list()
        .into_iter()
        .find(|job| job.name == name)
        .unwrap()
}

/// Waits until this is so, and fails if it never is.
async fn until(what: &str, mut done: impl FnMut() -> bool) {
    let start = Instant::now();
    while !done() {
        assert!(start.elapsed() < ms(3000), "never: {what}");
        sleep(ms(5)).await;
    }
}

#[tokio::test]
async fn every_mistake_is_told_at_the_start() {
    let error = Scheduler::new()
        .timeout("1s")
        .zone("Africa/Atlantis")
        .every("soon", "a", nothing)
        .cron("0 9 * * someday", "b", nothing)
        .cron("0 0 30 2 *", "never", nothing)
        .daily("25:00", "c", nothing)
        .jitter("x")
        .every("1s", "twice", nothing)
        .every("2s", "twice", nothing)
        .every("1s", "", nothing)
        .lease("1ms")
        .start()
        .unwrap_err();
    assert_eq!(error.status(), 400);
    let text = error.message();
    for part in [
        "Write `timeout` after the job",
        "\"Africa/Atlantis\" is not a time zone",
        "Job \"a\": \"soon\" is not a duration",
        "Job \"b\": \"0 9 * * someday\" is not a cron expression",
        "Job \"never\": Its time never comes",
        "Job \"c\": \"25:00\" is not a time of day",
        "Job \"c\": jitter",
        "Job \"twice\": There are two jobs with this name",
        "Job \"\": A name cannot be empty",
        "A lease has to be 100ms",
    ] {
        assert!(text.contains(part), "{part:?} is not in:\n{text}");
    }
    assert!(
        Scheduler::new()
            .every("0s", "a", nothing)
            .run()
            .await
            .is_err()
    );
}

#[test]
fn outside_tokio_it_is_an_error_and_not_a_panic() {
    assert!(Scheduler::new().every("1s", "a", nothing).start().is_err());
}

#[tokio::test]
async fn a_run_that_is_going_is_not_started_again() {
    let (now, most) = (Arc::new(AtomicU32::new(0)), Arc::new(AtomicU32::new(0)));
    let work = {
        let (now, most) = (now.clone(), most.clone());
        move || {
            let (now, most) = (now.clone(), most.clone());
            async move {
                most.fetch_max(now.fetch_add(1, SeqCst) + 1, SeqCst);
                sleep(ms(70)).await;
                now.fetch_sub(1, SeqCst);
                Ok(())
            }
        }
    };
    let handle = Scheduler::new()
        .every("20ms", "slow", work)
        .start()
        .unwrap();
    until("running", || state(&handle, "slow").running).await;
    assert!(!handle.trigger("slow"));
    sleep(ms(400)).await;
    handle.stop().await;
    assert_eq!((now.load(SeqCst), most.load(SeqCst)), (0, 1));
    // Each run takes the place of about four times.
    assert!((2..=7).contains(&state(&handle, "slow").runs), "{handle:?}");
}

#[tokio::test]
async fn failures_panics_and_timeouts_are_written_down_and_it_goes_on() {
    let handle = Scheduler::new()
        .every("20ms", "fails", || async {
            Err(Error::conflict("No paper."))
        })
        .every("20ms", "panics", || async { panic!("oh {}", "no") })
        .every("20ms", "panics early", || -> std::future::Ready<Result> {
            panic!("early")
        })
        .every("20ms", "hangs", || async {
            std::future::pending::<()>().await;
            Ok(())
        })
        .timeout("30ms")
        .every("20ms", "fine", nothing)
        .start()
        .unwrap();
    until("two of each", || {
        handle.list().iter().all(|job| job.runs >= 2)
    })
    .await;
    for (name, error) in [
        ("fails", "No paper."),
        ("panics", "It panicked: oh no"),
        ("panics early", "It panicked: early"),
        ("hangs", "It took longer than 30ms and was stopped."),
    ] {
        let state = state(&handle, name);
        assert_eq!(state.last_error.as_deref(), Some(error));
        assert_eq!(state.failures, state.runs);
    }
    let fine = state(&handle, "fine");
    assert_eq!((fine.failures, fine.last_error), (0, None));
    assert!(fine.last_run.is_some() && fine.last_took.is_some());
    handle.stop().await;
}

#[tokio::test]
async fn pause_resume_trigger_and_next() {
    let runs = Arc::new(AtomicU32::new(0));
    let count = {
        let runs = runs.clone();
        move |run: Run| {
            assert_eq!((run.name.as_str(), run.triggered), ("daily", true));
            runs.fetch_add(1, SeqCst);
            async { Ok(()) }
        }
    };
    let handle = Scheduler::new()
        .zone("Africa/Lagos")
        .daily("09:00", "daily", count)
        .every("20ms", "often", nothing)
        .start()
        .unwrap();

    let next = handle.next("daily").unwrap();
    assert_eq!(next.format("%H:%M:%S %Z").to_string(), "09:00:00 WAT");
    assert!(handle.trigger("daily"));
    until("triggered", || state(&handle, "daily").runs == 1).await;
    assert_eq!((runs.load(SeqCst), handle.next("daily")), (1, Some(next)));

    assert!(handle.pause("often"));
    until("not running", || !state(&handle, "often").running).await;
    let before = state(&handle, "often");
    assert!(before.paused && handle.next("often").is_none());
    sleep(ms(80)).await;
    assert_eq!(state(&handle, "often").runs, before.runs);
    assert!(handle.resume("often"));
    until("runs again", || state(&handle, "often").runs > before.runs).await;

    assert!(!handle.trigger("nobody") && !handle.pause("nobody") && !handle.resume("nobody"));
    assert!(handle.next("nobody").is_none());
    handle.stop().await;
    assert!(!handle.trigger("daily"));
}

#[tokio::test]
async fn once_is_once_and_jitter_makes_it_later() {
    let handle = Scheduler::new()
        .once("30ms", "warm up", nothing)
        .every("100ms", "spread", |run: Run| async move {
            let late = chrono::Utc::now().signed_duration_since(run.planned);
            if late.num_milliseconds() < 0 {
                Err(Error::internal("Too early."))
            } else {
                Ok(())
            }
        })
        .jitter("50ms")
        .start()
        .unwrap();
    until("spread", || state(&handle, "spread").runs >= 3).await;
    let once = state(&handle, "warm up");
    assert_eq!((once.runs, once.next), (1, None));
    assert_eq!(state(&handle, "spread").failures, 0);
    handle.stop().await;
}

#[tokio::test]
async fn stopping_lets_runs_finish_or_cuts_them_off() {
    let slow = |take: u64| {
        move || async move {
            sleep(ms(take)).await;
            Ok(())
        }
    };
    let patient = Scheduler::new()
        .every("10ms", "slow", slow(150))
        .start()
        .unwrap();
    let strict = Scheduler::new()
        .every("10ms", "slow", slow(60_000))
        .grace("50ms");
    let strict = strict.start().unwrap();
    until("running", || {
        state(&patient, "slow").running && state(&strict, "slow").running
    })
    .await;

    let start = Instant::now();
    tokio::join!(patient.stop(), strict.stop());
    assert!(start.elapsed() < ms(1500));
    assert_eq!(
        (
            state(&patient, "slow").runs,
            state(&patient, "slow").failures
        ),
        (1, 0)
    );
    assert!(
        state(&strict, "slow")
            .last_error
            .unwrap()
            .contains("cut off")
    );

    let done = Scheduler::new()
        .every("10ms", "a", nothing)
        .run_until(sleep(ms(30)))
        .await;
    assert!(done.is_ok());
}
