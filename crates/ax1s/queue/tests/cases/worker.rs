//! Cases with real workers.

use crate::common::{Letter, Number, Place, sleep, until};
use ax1s_queue::{Backoff, Error, Queue, Result, State, Task, Worker};
use std::{
    collections::HashMap,
    sync::{
        Arc, Mutex,
        atomic::{AtomicU32, Ordering::SeqCst},
    },
    time::{Duration, Instant},
};

type Seen = Arc<Mutex<Vec<(u32, u32)>>>;

fn quick(queue: &Queue) -> Worker {
    Worker::new(queue.clone()).backoff(Backoff::new("5ms", "20ms"))
}

/// Ends when nothing is ready, waiting or running.
async fn drained(queue: &Queue) {
    until("the queue is empty", async || {
        let counts = queue.counts().await.expect("counts");
        counts.ready + counts.waiting + counts.running == 0
    })
    .await;
}

pub async fn many_workers_do_each_job_once(place: &Place) -> Result {
    const JOBS: u32 = 2000;
    let queue = &place.queue;
    let seen = Arc::new(Mutex::new(HashMap::new()));
    let done = tokio::sync::watch::Sender::new(false);
    let mut workers = tokio::task::JoinSet::new();
    for _ in 0..5 {
        let (seen, mut done) = (seen.clone(), done.subscribe());
        let worker = quick(queue).concurrency(20).on(move |job: Task<Number>| {
            let seen = seen.clone();
            async move {
                tokio::task::yield_now().await;
                *seen.lock().unwrap().entry(job.0).or_insert(0) += 1;
                Ok(())
            }
        });
        workers.spawn(worker.run_until(async move { done.wait_for(|done| *done).await.is_ok() }));
    }
    for start in (0..JOBS).step_by(500) {
        queue.push_many((start..start + 500).map(Number)).await?;
    }
    drained(queue).await;
    done.send_replace(true);
    while let Some(ended) = workers.join_next().await {
        ended??;
    }
    let seen = seen.lock().unwrap().clone();
    assert_eq!(seen.len(), JOBS as usize);
    assert!(seen.values().all(|times| *times == 1));
    assert_eq!(queue.counts().await?, Default::default());
    Ok(())
}

pub async fn errors_panics_and_timeouts_try_again(place: &Place) -> Result {
    async fn stumble(job: Task<Number>) -> Result {
        job.get::<Seen>()?.lock().unwrap().push((job.0, job.attempt()));
        match (job.0, job.attempt()) {
            (_, 3) => return Ok(()),
            (1, _) => return Err(Error::unavailable("not yet")),
            (2, _) => panic!("oh no"),
            _ => sleep(5000).await,
        }
        Ok(())
    }
    let seen = Seen::default();
    let queue = &place.queue;
    queue.push_many([Number(1), Number(2), Number(3)]).await?;
    queue.push(Number(2)).retries(0).await?;
    quick(queue).on(stumble).with(seen.clone()).timeout("50ms").run_until(drained(queue)).await?;

    let mut seen = seen.lock().unwrap().clone();
    seen.sort_unstable();
    let want = [(1, 1), (1, 2), (1, 3), (2, 1), (2, 1), (2, 2), (2, 3), (3, 1), (3, 2), (3, 3)];
    assert_eq!(seen, want);
    let failed = queue.failed().await?;
    assert_eq!(failed.len(), 1);
    assert_eq!(failed[0].error, "It panicked: oh no");
    Ok(())
}

pub async fn giving_up_and_unreadable_jobs_fail_at_once(place: &Place) -> Result {
    let queue = &place.queue;
    // A job of the same name, but of another shape.
    #[derive(serde::Serialize, serde::Deserialize, ax1s_queue::Job)]
    #[job(name = "Number", retries = 9)]
    struct Old {
        number: u32,
    }
    queue.push(Old { number: 1 }).await?;
    queue.push(Number(2)).await?;
    let worker = quick(queue)
        .on(async |job: Task<Number>| Err(job.give_up(Error::invalid("no such number"))));
    worker.run_until(drained(queue)).await?;
    let failed = queue.failed().await?;
    assert_eq!(failed.iter().map(|job| job.attempt).collect::<Vec<_>>(), [1, 1]);
    assert_eq!(failed[0].error, "no such number");
    assert!(failed[1].error.contains("not a Number"), "{}", failed[1].error);
    Ok(())
}

pub async fn a_long_job_is_held(place: &Place) -> Result {
    let queue = &place.queue;
    let runs = Arc::new(AtomicU32::new(0));
    let worker = || {
        let runs = runs.clone();
        quick(queue).lease("300ms").poll("20ms").timeout("200ms").on(move |job: Task<Number>| {
            let runs = runs.clone();
            async move {
                runs.fetch_add(1, SeqCst);
                job.extend("5s");
                sleep(900).await;
                Ok(())
            }
        })
    };
    queue.push(Number(1)).await?;
    tokio::try_join!(worker().run_until(drained(queue)), worker().run_until(drained(queue)))?;
    assert_eq!(runs.load(SeqCst), 1);
    assert_eq!(queue.counts().await?.failed, 0);
    Ok(())
}

pub async fn a_cancelled_job_is_stopped(place: &Place) -> Result {
    let queue = &place.queue;
    let flag = Arc::new(());
    let inside = flag.clone();
    let id = queue.push(Number(1)).await?.id;
    let worker = quick(queue).lease("150ms").on(move |_: Task<Number>| {
        let inside = inside.clone();
        async move {
            sleep(20_000).await;
            drop(inside);
            Ok(())
        }
    });
    worker
        .run_until(async {
            until("it runs", async || Arc::strong_count(&flag) == 3).await;
            assert!(queue.cancel(&id).await.expect("cancel"));
            until("it was stopped", async || Arc::strong_count(&flag) == 2).await;
        })
        .await?;
    assert_eq!(queue.counts().await?, Default::default());
    Ok(())
}

pub async fn stopping_waits_and_gives_back(place: &Place) -> Result {
    let queue = &place.queue;
    let started = Arc::new(AtomicU32::new(0));
    let count = started.clone();
    let quick_one = queue.push(Number(100)).await?.id;
    let slow_one = queue.push(Number(20_000)).await?.id;
    let worker = quick(queue).grace("300ms").on(move |job: Task<Number>| {
        count.fetch_add(1, SeqCst);
        async move {
            sleep(job.0.into()).await;
            Ok(())
        }
    });
    worker.run_until(until("both run", async || started.load(SeqCst) == 2)).await?;
    assert!(queue.find(&quick_one).await?.is_none());
    let job = queue.find(&slow_one).await?.expect("the slow job");
    assert_eq!((job.state, job.attempt), (State::Ready, 0));
    Ok(())
}

pub async fn an_idle_worker_wakes_at_once(place: &Place) -> Result {
    let queue = &place.queue;
    let (tell, mut told) = tokio::sync::mpsc::unbounded_channel();
    let on_letter = tell.clone();
    let worker = quick(queue)
        .poll("30s")
        .on(move |job: Task<Number>| {
            let _ = tell.send(job.0);
            async { Ok(()) }
        })
        .on(move |_: Task<Letter>| {
            let _ = on_letter.send(0);
            async { Ok(()) }
        });
    let push = async {
        sleep(300).await;
        let start = Instant::now();
        for number in 1..=3 {
            queue.push(Number(number)).await.expect("push");
            assert_eq!(told.recv().await, Some(number));
            sleep(20).await;
        }
        queue.push(Letter { text: String::new() }).delay("100ms").await.expect("push");
        assert_eq!(told.recv().await, Some(0));
        start.elapsed()
    };
    let (sender, receiver) = tokio::sync::oneshot::channel();
    let push = async { sender.send(push.await) };
    worker.run_until(push).await?;
    assert!(receiver.await? < Duration::from_secs(5));
    Ok(())
}

pub async fn a_burst_of_delayed_jobs_is_on_time(place: &Place) -> Result {
    let queue = &place.queue;
    let start = Instant::now();
    let done = Arc::new(AtomicU32::new(0));
    let count = done.clone();
    queue.push_many((0..1200).map(Number)).delay("400ms").await?;
    let worker = quick(queue).concurrency(100).on(move |_: Task<Number>| {
        assert!(start.elapsed() >= Duration::from_millis(390));
        count.fetch_add(1, SeqCst);
        async { Ok(()) }
    });
    worker.run_until(drained(queue)).await?;
    assert_eq!(done.load(SeqCst), 1200);
    assert_eq!(queue.counts().await?.failed, 0);
    Ok(())
}

#[cfg(any(feature = "redis", feature = "db"))]
pub async fn servers_share_the_jobs(place: &Place) -> Result {
    let (queue, other) = (&place.queue, place.other().await?);
    let seen = Seen::default();
    let list = seen.clone();
    let worker = quick(&other).poll("30s").on(move |job: Task<Number>| {
        list.lock().unwrap().push((job.0, job.attempt()));
        async { Ok(()) }
    });
    let start = Instant::now();
    worker
        .run_until(async {
            sleep(300).await;
            queue.push(Number(1)).await.expect("push");
            queue.push(Number(2)).delay("200ms").await.expect("push");
            until("both ran", async || seen.lock().unwrap().len() == 2).await;
        })
        .await?;
    assert_eq!(*seen.lock().unwrap(), [(1, 1), (2, 1)]);
    assert!(start.elapsed() < Duration::from_secs(5), "{:?}", start.elapsed());
    Ok(())
}
