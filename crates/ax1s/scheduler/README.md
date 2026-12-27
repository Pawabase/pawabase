# ax1s-scheduler

Cron and intervals, with time zones, across one server or many.

```sh
cargo add ax1s-scheduler
```

```rust,no_run
use ax1s_core::Result;
use ax1s_scheduler::Scheduler;

async fn beat() -> Result {
    Ok(())
}

async fn send_report() -> Result {
    Ok(())
}

#[tokio::main]
async fn main() -> Result {
    Scheduler::new()
        .zone("Africa/Lagos")
        .every("30s", "heartbeat", beat)
        .cron("0 9 * * mon-fri", "daily report", send_report)
        .run()
        .await
}
```

`run` ends at Ctrl-C or SIGTERM, after what still runs is done. A second Ctrl-C does not wait.

- A run that is still going is never started a second time.
- What was missed while the program was off, or by more than a minute, is not made up for.
- A wrong expression, zone, duration or name is an error at the start. All of them are told at once.
- A job that fails or panics is logged, and runs again at its next time.

## When

| | |
|---|---|
| `.every("30s", name, job)` | again and again, the first time 30 seconds after the start |
| `.cron("0 9 * * mon-fri", name, job)` | minute, hour, day, month, weekday; seconds in front if you want |
| `.daily("09:00", name, job)` | every day at this time |
| `.once("10s", name, job)` | one time, 10 seconds after the start |

Times are in UTC unless you set a `zone`. When the clocks change, `30 2 * * *` runs right after the
hour that is skipped, and once in the hour that comes twice. Something like `*/30 * * * *` follows
the clock: not in the skipped hour, and in both of the doubled ones.

## What

A job is an `async fn() -> Result`, or one that takes the `Run`, with its name and planned time. To
give it something of yours, use a closure:

```rust,no_run
# use ax1s_core::Result;
# use ax1s_scheduler::{Run, Scheduler};
# #[derive(Clone)] struct Mailer;
# impl Mailer { async fn report(&self, day: String) -> Result { Ok(()) } }
# fn example(mailer: Mailer) {
let scheduler = Scheduler::new().daily("00:05", "report", move |run: Run| {
    let mailer = mailer.clone();
    async move { mailer.report(run.planned.format("%d %B").to_string()).await }
});
# }
```

These are for the job right before them:

```rust,no_run
# use ax1s_scheduler::Scheduler;
# async fn send_report() -> ax1s_core::Result { Ok(()) }
# let _ =
Scheduler::new()
    .daily("09:00", "report", send_report)
    .timeout("10m")     // stopped after this, and failed
    .jitter("2m")       // starts up to this much later, by chance
# ;
```

## From elsewhere in your program

```rust,no_run
# async fn example(scheduler: ax1s_scheduler::Scheduler) -> ax1s_core::Result {
let scheduler = scheduler.start()?;

scheduler.trigger("daily report");       // now; false if it cannot
scheduler.pause("heartbeat");
scheduler.resume("heartbeat");
scheduler.next("daily report");          // when it runs next
scheduler.list();                        // last run, how long, last error, runs, failures
scheduler.stop().await;                  // lets what runs finish
# Ok(())
# }
```

The handle can be cloned. Dropping it does not stop anything. `.grace("30s")` on the scheduler limits
how long `stop` and `run` wait before they cut off what still runs.

## Several servers

Only one of them runs each time, and never two at once:

```rust,ignore
Scheduler::new().once_across(&db)                                    // feature postgres, mysql or sqlite
Scheduler::new().once_across(Redis::connect("redis://…").await?)     // feature redis, or tls for rediss://…
Scheduler::new().once_across(Memory::new())                          // in one program, for tests
```

`Database::new(&db).table("…")` and `Redis::prefix("…")` choose other names, which programs that
share a store need when their jobs have the same names. For any other store, implement `Claims`.

- With this, `every` counts from 1 January 1970 in UTC and not from the start, so that all servers
  have the same times: `"10m"` is at :00, :10, :20.
- The clocks of the servers may differ by a few minutes. A time stays taken for ten minutes and more.
- A server that dies in the middle of a job keeps it for 30 more seconds (`.lease("30s")`). The run
  it was in is not done again.
- When the store cannot be reached, shared jobs are left out, with a warning in the log.
- `once` jobs belong to their server: every one runs its own. `pause` is also for one server only.

## Limits

- A server that loses the store for longer than the lease while a job runs may see another start the
  same job. Nothing outside the store can prevent that; write jobs that survive being run twice.
- A job that blocks its thread cannot be stopped by `timeout` or `grace`. Use
  `tokio::task::spawn_blocking` for such work.
- Catching a panic needs `panic = "unwind"`, which is what Cargo does unless you change it.
- Nothing is kept between starts: the numbers in `list` are those of this process.
