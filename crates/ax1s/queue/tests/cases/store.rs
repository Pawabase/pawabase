//! Cases that speak to the store itself, so that nothing else decides the timing.

use crate::common::{Letter, Number, Place, sleep, take};
use ax1s_queue::{
    Id, Result, State,
    store::{Outcome, Settled, Taken},
};
use futures_util::future::try_join_all;
use std::time::{Duration, SystemTime};

const NAMES: &[&str] = &["Number", "letter/v1"];

fn payloads(jobs: &[Taken]) -> Vec<&str> {
    jobs.iter().map(|job| job.payload.as_str()).collect()
}

async fn end(place: &Place, job: &Taken, outcome: Outcome) -> Result {
    place.queue.store().settle(&[Settled { claim: job.claim, outcome }]).await
}

fn failed(error: &str) -> Outcome {
    Outcome::Failed { error: error.into() }
}

pub async fn urgent_first_then_oldest_and_delayed_later(place: &Place) -> Result {
    let queue = &place.queue;
    queue.push_many([Number(1), Number(2)]).await?;
    queue.push(Number(3)).urgent().await?;
    queue.push(Number(4)).priority(-5).await?;
    queue.push(Number(5)).priority(7).await?;
    queue.push(Number(6)).delay("1500ms").urgent().await?;
    queue.push(Number(7)).at(SystemTime::now() + Duration::from_secs(60)).await?;
    queue.push(Number(8)).at(SystemTime::UNIX_EPOCH).priority(-6).await?;

    assert_eq!(payloads(&take(queue, NAMES, 3, 60_000).await?), ["3", "5", "1"]);
    assert_eq!(payloads(&take(queue, NAMES, 9, 60_000).await?), ["2", "4", "8"]);
    let counts = queue.counts().await?;
    assert_eq!((counts.ready, counts.waiting, counts.running), (0, 2, 6));
    sleep(1550).await;
    assert_eq!(payloads(&take(queue, NAMES, 9, 60_000).await?), ["6"]);
    Ok(())
}

pub async fn a_lease_that_ran_out_goes_to_another(place: &Place) -> Result {
    let queue = &place.queue;
    let id = queue.push(Number(1)).await?.id;
    let slow = take(queue, NAMES, 1, 100).await?.remove(0);
    assert!(take(queue, NAMES, 1, 100).await?.is_empty());
    sleep(150).await;
    let quick = take(queue, NAMES, 1, 60_000).await?.remove(0);
    assert_eq!((quick.claim.id, quick.attempt, quick.tries), (id, 2, 3));

    // The slow one is too late with everything.
    let minute = Duration::from_secs(60);
    end(place, &slow, Outcome::Done).await?;
    end(place, &slow, failed("late")).await?;
    end(place, &slow, Outcome::Returned).await?;
    let lost = queue.store().extend(&[slow.claim, quick.claim], minute).await?;
    assert_eq!(lost, [slow.claim]);
    assert_eq!(queue.counts().await?.running, 1);

    end(place, &quick, Outcome::Done).await?;
    assert!(queue.find(&id).await?.is_none());
    assert_eq!(queue.store().extend(&[quick.claim], minute).await?, [quick.claim]);
    Ok(())
}

pub async fn a_job_that_kills_its_worker_ends_among_the_failed(place: &Place) -> Result {
    let queue = &place.queue;
    let id = queue.push(Number(1)).retries(1).unique("one").await?.id;
    for attempt in 1..=2 {
        assert_eq!(take(queue, NAMES, 1, 60).await?[0].attempt, attempt);
        sleep(100).await;
    }
    assert!(take(queue, NAMES, 1, 60).await?.is_empty());
    let job = queue.failed().await?.remove(0);
    assert_eq!((job.id, job.attempt), (id, 2));
    assert!(job.error.contains("worker stopped"), "{}", job.error);
    assert!(!queue.push(Number(1)).unique("one").await?.duplicate);
    Ok(())
}

pub async fn a_unique_key_is_held_until_the_end(place: &Place) -> Result {
    let queue = &place.queue;
    let pushes = (0..20).map(|n| queue.push(Number(n)).unique("Key").into_future());
    let pushed = try_join_all(pushes).await?;
    assert_eq!(pushed.iter().filter(|job| !job.duplicate).count(), 1);
    assert!(pushed.iter().all(|job| job.id == pushed[0].id));

    // Other letters, a space, and another type of job are other keys.
    assert!(!queue.push(Number(1)).unique("key").delay("1h").await?.duplicate);
    assert!(!queue.push(Number(1)).unique("Key ").delay("1h").await?.duplicate);
    let letter = Letter { text: String::new() };
    assert!(!queue.push(letter).unique("Key").delay("1h").await?.duplicate);

    for outcome in [Outcome::Done, failed("no")] {
        let job = take(queue, NAMES, 9, 60_000).await?.remove(0);
        assert!(queue.push(Number(1)).unique("Key").await?.duplicate);
        end(place, &job, Outcome::Retry { wait: Duration::ZERO, error: "x".into() }).await?;
        assert!(queue.push(Number(1)).unique("Key").await?.duplicate);
        let job = take(queue, NAMES, 9, 60_000).await?.remove(0);
        end(place, &job, outcome).await?;
        assert!(!queue.push(Number(1)).unique("Key").await?.duplicate);
    }
    Ok(())
}

pub async fn only_known_names_and_queues_in_order(place: &Place) -> Result {
    let queue = &place.queue;
    let letter = Letter { text: "hi".into() };
    queue.push(letter.clone()).urgent().await?;
    queue.push(letter).on("default").await?;
    queue.push(Number(1)).await?;
    queue.push(Number(2)).on("elsewhere").await?;

    assert!(take(queue, &["Other"], 9, 60_000).await?.is_empty());
    assert_eq!(payloads(&take(queue, &["Number"], 9, 60_000).await?), ["1"]);
    let jobs = take(queue, NAMES, 9, 60_000).await?;
    assert_eq!(jobs.len(), 2);
    // "default" is looked in before "post", however urgent.
    assert_eq!((jobs[0].tries, &*jobs[0].name), (1, "letter/v1"));
    assert_eq!(jobs[0].timeout, Some(Duration::from_secs(20)));
    let first = queue.find(&jobs[0].claim.id).await?.map(|job| job.queue);
    assert_eq!(first.as_deref(), Some("default"));
    assert_eq!(queue.counts().await?.ready, 1);
    Ok(())
}

pub async fn failed_jobs_are_paged_replayed_and_forgotten(place: &Place) -> Result {
    let queue = &place.queue;
    let ids = queue.push_many((0..5).map(Number)).await?;
    for job in take(queue, NAMES, 9, 60_000).await? {
        end(place, &job, failed(&format!("no {}", job.payload))).await?;
    }
    let page = queue.failed().limit(2).await?;
    assert_eq!([page[0].id, page[1].id], [ids[4], ids[3]]);
    assert_eq!((page[0].error.as_str(), page[0].state), ("no 4", State::Failed));
    assert_eq!(page[0].read::<Number>()?, Number(4));
    assert!(page[0].due.elapsed().is_ok_and(|ago| ago < Duration::from_secs(60)));

    // A page can go on from a job that is no longer there.
    assert!(queue.replay(&ids[3]).await?);
    assert!(!queue.replay(&ids[3]).await?);
    assert!(!queue.forget(&ids[3]).await?);
    assert!(queue.forget(&ids[4]).await?);
    let page = queue.failed().before(&ids[3]).await?;
    assert_eq!(page.iter().map(|job| job.id).collect::<Vec<_>>(), [ids[2], ids[1], ids[0]]);

    let again = take(queue, NAMES, 9, 60_000).await?.remove(0);
    assert_eq!((again.claim.id, again.claim.turn, again.attempt), (ids[3], 2, 1));
    assert_eq!(queue.replay_all().await?, 3);
    assert_eq!(payloads(&take(queue, NAMES, 9, 60_000).await?), ["0", "1", "2"]);
    assert_eq!(queue.counts().await?.failed, 0);
    Ok(())
}

pub async fn cancel_find_and_clear(place: &Place) -> Result {
    let queue = &place.queue;
    let later = queue.push(Number(1)).delay("1h").urgent().unique("k").await?.id;
    let job = queue.find(&later).await?.expect("the job");
    assert_eq!((job.state, job.priority, job.name.as_str()), (State::Waiting, 100, "Number"));
    let wait = job.due.duration_since(SystemTime::now()).unwrap_or_default().as_secs();
    assert!((3500..=3605).contains(&wait), "{wait}");
    assert!(queue.cancel(&later).await?);
    assert!(!queue.cancel(&later).await?);
    assert!(!queue.push(Number(1)).unique("k").await?.duplicate);

    let running = take(queue, NAMES, 1, 60_000).await?.remove(0);
    assert!(queue.cancel(&running.claim.id).await?);
    assert_eq!(queue.store().extend(&[running.claim], Duration::from_secs(9)).await?.len(), 1);

    // More than one step of `clear`, in every state.
    queue.push_many((0..2500).map(Number)).await?;
    queue.push(Number(1)).delay("1h").unique("k").await?;
    let jobs = take(queue, NAMES, 2, 60_000).await?;
    end(place, &jobs[0], failed("no")).await?;
    assert_eq!(queue.clear().await?, 2501);
    assert_eq!(queue.counts().await?, Default::default());
    assert!(!queue.push(Number(1)).unique("k").await?.duplicate);
    assert!(queue.find(&Id::new()).await?.is_none());
    Ok(())
}

pub async fn odd_text_survives(place: &Place) -> Result {
    let queue = &place.queue;
    let text = "'; drop table jobs; -- \" \\ \0 \n 🦀 $1 ? {x}".to_string();
    queue.push(Letter { text: text.clone() }).unique("it's 🦀 \\").await?;
    let job = take(queue, NAMES, 1, 60_000).await?.remove(0);
    assert_eq!(serde_json::from_str::<Letter>(&job.payload)?.text, text);
    end(place, &job, failed("it's \\ 🦀")).await?;
    assert_eq!(queue.failed().await?[0].error, "it's \\ 🦀");

    assert!(queue.push(Number(1)).unique("").await.is_err());
    assert!(queue.push(Number(1)).on("a\nb").await.is_err());
    assert!(queue.push(Number(1)).on("x".repeat(101)).urgent().await.is_err());
    assert!(queue.push_many(Vec::<Number>::new()).await?.is_empty());
    Ok(())
}

#[cfg(feature = "db")]
pub async fn within_a_transaction(place: &Place) -> Result {
    use ax1s_queue::Error;
    let queue = &place.queue;
    let (db, _) = place.db.as_ref().expect("a database");
    let result: Result = db
        .transaction(async |tx| {
            queue.push(Number(1)).within(&tx).await?;
            queue.push(Number(2)).unique("k").within(&tx).await?;
            Err(Error::conflict("no"))
        })
        .await;
    assert!(result.is_err());
    assert_eq!(queue.counts().await?.ready, 0);

    db.transaction(async |tx| {
        assert!(!queue.push(Number(3)).unique("k").within(&tx).await?.duplicate);
        assert!(queue.push(Number(4)).unique("k").within(&tx).await?.duplicate);
        queue.push_many([Number(5)]).within(&tx).await?;
        Ok(())
    })
    .await?;
    assert_eq!(payloads(&take(queue, NAMES, 9, 60_000).await?), ["3", "5"]);

    let memory = ax1s_queue::Queue::memory();
    let wrong = db.transaction(async |tx| memory.push(Number(1)).within(&tx).await).await;
    assert!(wrong.is_err());
    Ok(())
}
