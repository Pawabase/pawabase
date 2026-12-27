//! The place where jobs are kept goes away while they run, and comes back.
#![cfg(any(feature = "redis", feature = "postgres", feature = "mysql"))]

use ax1s_core::Id;
use ax1s_queue::{Job, Queue, Task, Worker};
use serde::{Deserialize, Serialize};
use std::{collections::HashSet, env, sync::Arc, time::Duration};
use tokio::{
    io::copy_bidirectional,
    net::{TcpListener, TcpStream},
    sync::{Mutex, watch},
    time::{sleep, timeout},
};

#[derive(Serialize, Deserialize, Job)]
struct Count(u32);

/// Stands before a server, and can cut every connection to it.
async fn proxy(server: String) -> (String, watch::Sender<bool>) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap().to_string();
    let (up, seen) = watch::channel(true);
    tokio::spawn(async move {
        while let Ok((mut one, _)) = listener.accept().await {
            let (mut seen, server) = (seen.clone(), server.clone());
            tokio::spawn(async move {
                if !*seen.borrow() {
                    return;
                }
                let Ok(mut two) = TcpStream::connect(server).await else { return };
                tokio::select! {
                    _ = copy_bidirectional(&mut one, &mut two) => {}
                    _ = seen.wait_for(|up| !up) => {}
                }
            });
        }
    });
    (address, up)
}

/// Cuts the connections in the middle of the work. Every job has to be done in the end.
async fn survives(queue: Queue, up: &watch::Sender<bool>) {
    const JOBS: u32 = 300;
    queue.push_many((0..JOBS).map(Count)).await.unwrap();
    let done = Arc::new(Mutex::new(HashSet::new()));
    let work = {
        let done = done.clone();
        move |job: Task<Count>| {
            let done = done.clone();
            async move {
                sleep(Duration::from_millis(20)).await;
                done.lock().await.insert(job.0);
                Ok(())
            }
        }
    };
    let worker = Worker::new(queue.clone()).on(work).concurrency(10).lease("2s").poll("100ms");
    let (stop, stopped) = tokio::sync::oneshot::channel::<()>();
    let running = tokio::spawn(worker.run_until(stopped));

    while done.lock().await.len() < 60 {
        sleep(Duration::from_millis(5)).await;
    }
    up.send_replace(false);
    sleep(Duration::from_millis(1500)).await;
    assert!(!running.is_finished(), "the worker gave up");
    assert!(done.lock().await.len() < JOBS as usize, "nothing was cut");
    up.send_replace(true);

    let all = async {
        loop {
            let left = match queue.counts().await {
                Ok(counts) => counts.ready + counts.waiting + counts.running,
                Err(_) => 1,
            };
            if left == 0 {
                return;
            }
            sleep(Duration::from_millis(50)).await;
        }
    };
    assert!(timeout(Duration::from_secs(25), all).await.is_ok(), "{:?}", queue.counts().await);
    assert_eq!(done.lock().await.len(), JOBS as usize);
    assert_eq!(queue.counts().await.unwrap().failed, 0);
    stop.send(()).unwrap();
    running.await.unwrap().unwrap();
    queue.clear().await.unwrap();
}

/// The address with another server in it, and that server.
fn split(url: &str) -> (String, String) {
    let start = url.find('@').or_else(|| url.find("//").map(|i| i + 1)).unwrap() + 1;
    let end = url[start..].find('/').map_or(url.len(), |i| start + i);
    (format!("{}HERE{}", &url[..start], &url[end..]), url[start..end].to_owned())
}

fn address(name: &str, otherwise: &str) -> String {
    env::var(name).unwrap_or_else(|_| otherwise.into())
}

#[cfg(feature = "redis")]
#[tokio::test(flavor = "multi_thread")]
async fn redis() {
    let (url, server) = split(&address("AX1S_REDIS", "redis://127.0.0.1:15502"));
    let (here, up) = proxy(server).await;
    let queue = Queue::redis(url.replace("HERE", &here)).prefix(Id::new().to_string());
    survives(queue.await.unwrap(), &up).await;
}

#[cfg(any(feature = "postgres", feature = "mysql"))]
async fn database(url: String) {
    let (url, server) = split(&url);
    let (here, up) = proxy(server).await;
    let db =
        ax1s_db::Db::options(url.replace("HERE", &here)).timeout("3s").connect().await.unwrap();
    let table = format!("o{}", Id::new().to_string().to_lowercase());
    survives(Queue::db(&db).table(&table).await.unwrap(), &up).await;
    db.script(&format!("drop table {table}")).await.unwrap();
}

#[cfg(feature = "postgres")]
#[tokio::test(flavor = "multi_thread")]
async fn postgres() {
    database(address("AX1S_POSTGRES", "postgres://postgres@127.0.0.1:15501/ax1s")).await;
}

#[cfg(feature = "mysql")]
#[tokio::test(flavor = "multi_thread")]
async fn mysql() {
    database(address("AX1S_MYSQL", "mysql://root@127.0.0.1:15503/ax1s")).await;
}
