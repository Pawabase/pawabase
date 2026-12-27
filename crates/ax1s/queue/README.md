# ax1s-queue

Background jobs: push a struct, and a worker runs it, now or later, and again when it failed. Jobs are
kept in memory, Redis, Postgres, MySQL or SQLite, and the code is the same for all of them.

```sh
cargo add ax1s-queue                      # in memory
cargo add ax1s-queue --features redis     # or postgres, mysql, sqlite; several at once are fine
```

## Push

```rust
use ax1s_queue::{Job, Queue, Result};
use serde::{Deserialize, Serialize};

#[derive(Serialize, Deserialize, Job)]
struct WelcomeEmail {
    to: String,
}

async fn example(to: String) -> Result {
    let queue = Queue::memory();

    queue.push(WelcomeEmail { to: to.clone() }).await?;

    let job = queue
        .push(WelcomeEmail { to })
        .delay("10m")
        .retries(5)
        .unique("welcome:42")              // once, however often it is pushed
        .urgent()
        .await?;
    println!("{} {}", job.id, job.duplicate);

    queue.push_many(["ada@example.com", "bob@example.com"].map(|to| WelcomeEmail { to: to.into() })).await?;
    Ok(())
}
```

| On a push | |
| --- | --- |
| `.delay("10m")`, `.at(time)` | Start it later. `at` takes a `SystemTime` or a `DateTime` of chrono |
| `.retries(5)` | Try it again this often after the first failure. 3 unless you say so |
| `.timeout("30s")` | Stop a try that takes longer |
| `.unique("key")` | One job of this type with this key, until it is done or has failed for good. Not for `push_many` |
| `.urgent()`, `.priority(n)` | Higher goes first. The usual is 0, urgent is 100. Within one priority the oldest goes first |
| `.on("queue")` | Another queue than the job's own |
| `.within(&tx)` | Only if your transaction is committed (databases) |

What is always so for a job can stand at the struct:

```rust
use ax1s_queue::Job;
use serde::{Deserialize, Serialize};

#[derive(Serialize, Deserialize, Job)]
#[job(name = "resize", queue = "pictures", retries = 5, timeout = "2m")]
struct ResizePicture {
    path: String,
}
```

The name is kept with every job; without `name` it is the name of the struct. Give a struct you rename its
old name, or jobs that are still in the queue find no handler.

## Work

```rust,no_run
use ax1s_queue::{Backoff, Error, Job, Queue, Result, Task, Worker};
use serde::{Deserialize, Serialize};

#[derive(Serialize, Deserialize, Job)]
struct WelcomeEmail {
    to: String,
}

struct Mailer;

impl Mailer {
    async fn send(&self, to: &str) -> Result {
        Ok(())
    }
}

async fn send_welcome(job: Task<WelcomeEmail>) -> Result {
    if !job.to.contains('@') {
        return Err(job.give_up(Error::invalid("This is not an email address.")));
    }
    job.get::<Mailer>()?.send(&job.to).await // an error tries again later, waiting longer each time
}

#[tokio::main]
async fn main() -> Result {
    Worker::new(Queue::memory())
        .on(send_welcome)
        .with(Mailer)
        .concurrency(50)
        .timeout("30s")
        .backoff(Backoff::new("5s", "10m"))
        .run()
        .await
}
```

A handler is an `async fn` that takes a `Task<J>`, or a closure that holds what it needs. A `Task` can be used
like the job, and also has `id()`, `attempt()`, `get::<T>()`, `give_up(error)`, and `extend("5m")` for a try
that needs longer than its timeout. `Task::new(job)` makes one to test a handler with.

| On a worker | | Unless you say so |
| --- | --- | --- |
| `.concurrency(50)` | Jobs at the same time | 10 |
| `.timeout("30s")` | How long one try may take | 10 minutes |
| `.backoff(Backoff::new("5s", "10m"))` | The wait after a failure: from, up to, twice as long each time | 1s to 1h |
| `.queues(["mail", "default"])` | Where to look. The first is emptied before the next | The queues its jobs name |
| `.with(thing)` | Something handlers reach with `job.get::<T>()`, one of each type | |
| `.lease("30s")` | When others may take the jobs of a worker that died | 30s |
| `.grace("30s")` | How long running jobs may go on when the worker is stopped | 30s |
| `.poll("1s")` | How often it looks without being woken | The store's own |

`run()` ends on Ctrl-C and SIGTERM: it takes no more jobs, waits for those that run, and gives back what is
left. `run_until(future)` does the same when a future ends. A worker takes only jobs it has a handler for, and
only as many as it has room for. When the store cannot be reached it logs that (with `tracing`) and tries again.

## What failed

A job that failed every time, or that you gave up, is kept, to look at and run again:

```rust
# async fn example(queue: ax1s_queue::Queue) -> ax1s_queue::Result {
for job in queue.failed().await? {
    println!("{} {}", job.name, job.error);
    queue.replay(&job.id).await?;
}
# Ok(())
# }
```

`failed()` gives the newest 100; `.limit(n)` and `.before(&id)` turn the pages. There are also `replay_all()`,
`forget(&id)`, `find(&id)`, `cancel(&id)`, `counts()` and `clear()`. Failed jobs are removed after 30 days
(`.keep_failed("7d")`). Jobs that are done are not kept.

## Where jobs are kept

```rust,ignore
let queue = Queue::memory();
let queue = Queue::redis("redis://127.0.0.1").prefix("shop").await?;
let queue = Queue::db(&db).await?;                                   // a Db of ax1s-db
let queue = Queue::db(&db).table("mail_jobs").poll("250ms").await?;
let queue = Queue::open("sqlite:jobs.db").await?;                    // the address chooses
let queue = Queue::new(MyStore::new());                              // your own: implement `Store`
```

| | Outlives the program | Many servers | Wakes an idle worker |
| --- | --- | --- | --- |
| Memory | no | no | at once |
| Redis 6.2+ | as Redis is set up to | yes | at once, on every server |
| Postgres, MySQL 8 | yes | yes | at once in the same program, others within a second (`poll`) |
| SQLite | yes | programs on one machine | the same |

### Together with your data

In a database, the job can be part of your transaction. It is there only if the order is:

```rust,ignore
db.transaction(async |tx| {
    tx.run(sql!("insert into orders (id) values ({id})")).await?;
    queue.push(SendReceipt { id }).within(&tx).await?;
    Ok(())
})
.await?;
```

## Good to know

- **A job can run twice.** When a worker dies, or cannot reach the store for longer than the lease, another
  runs the job again. Write jobs so that this does no harm; `job.id()` is the same at every try.
- A try that ends by killing the worker counts, so a job that crashes its worker ends among the failed.
- A handler that never waits (`.await`) cannot be timed out or stopped. Give long calculations to
  `tokio::task::spawn_blocking`.
- `cancel` stops a running job within a third of the lease, not at once.
- The oldest goes first, also after a retry or a replay. Jobs that run at the same time can end in any order.
- A replayed job no longer holds its unique key.
- Jobs of a type no worker handles stay in the queue. In a database many of them slow down the others in the
  same queue: give jobs with workers of their own a queue of their own.
- Memory holds a million jobs unless you set `Memory::new().limit(n)`; a push beyond that is an error. It keeps
  the last 10,000 failed ones.
- Redis must not evict keys (`maxmemory-policy noeviction`). `push_many` goes in steps of 1000 there, and each step is all or nothing. For a Redis Cluster, write
  `redis-cluster://one:7000,two:7000`. All keys of a prefix are on one of its servers. The feature `tls` is for `rediss://…`.
- When Redis or the database goes away, workers wait and go on when it is back. A job that ended meanwhile may run again.
- The table is made when it is not there. It is not changed when a later version of this package needs another.

## Speed

`cargo run --release --example speed --all-features -- memory: redis://…` measures it on your machine. Many jobs
are quickest with `push_many`; a worker takes and settles in groups by itself, larger ones with more `concurrency`.
