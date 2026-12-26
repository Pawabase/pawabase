use crate::world::World;
use kernel::events::Events;
use serde_json::{Value, json};
use std::time::Duration;

/// Writes down every run in a table, so running twice shows.
const COUNT: &str = "export default async (req: Request, ctx: any) => { const data = await req.json(); await ctx.sql`INSERT INTO ran (what, trigger) VALUES (${JSON.stringify(data)}, ${JSON.stringify(ctx.trigger)})`; if (data?.fail) throw new Error('not now'); return { done: data } }";
async fn world(name: &str) -> World {
    let world = World::new(name).await;
    world.sql("CREATE TABLE public.ran (id serial PRIMARY KEY, what text, trigger text, at timestamptz DEFAULT clock_timestamp()); GRANT ALL ON public.ran TO pawabase_sql; GRANT ALL ON SEQUENCE public.ran_id_seq TO pawabase_sql").await;
    world.function("count", COUNT, json!({"sql": true})).await;
    world
}
fn state(wanted: &'static str) -> impl Fn(&Value) -> bool {
    move |run| run["state"] == wanted
}

#[tokio::test(flavor = "multi_thread")]
async fn what_is_queued_runs_once_and_is_kept() {
    let world = world("queued").await;
    assert_eq!(
        world
            .anyone
            .with("", None)
            .post("/functions/v1/count?queue=1", json!({}))
            .await
            .status,
        401
    );
    let first = world
        .person("ada", &[])
        .post("/functions/v1/count?queue=1&key=order-1", json!({"n": 1}))
        .await;
    assert_eq!(first.status, 202);
    let id = first.json()["id"].as_str().unwrap().to_owned();
    assert_eq!(
        world
            .person("ada", &[])
            .post("/functions/v1/count?queue=1&key=order-1", json!({"n": 1}))
            .await
            .json()["id"],
        id.as_str(),
        "the same key is the same run"
    );
    assert_ne!(
        world
            .person("bob", &[])
            .post("/functions/v1/count?queue=1&key=order-1", json!({"n": 2}))
            .await
            .json()["id"],
        id.as_str(),
        "but not somebody else's"
    );
    let run = world
        .until(
            &format!("/functions/v1/manage/runs/{id}"),
            20,
            state("done"),
        )
        .await;
    assert_eq!(
        (
            &run["result"]["body"],
            &run["attempts"],
            run["started_by"].as_str()
        ),
        (&json!({"done": {"n": 1}}), &json!(1), Some("call")),
        "{run}"
    );
    let again = world
        .admin
        .post(
            &format!("/functions/v1/manage/runs/{id}/replay"),
            Value::Null,
        )
        .await;
    assert_eq!(again.status, 202);
    world
        .until(
            &format!(
                "/functions/v1/manage/runs/{}",
                again.json()["id"].as_str().unwrap()
            ),
            20,
            state("done"),
        )
        .await;
    assert_eq!(
        world
            .number("SELECT count(*) FROM ran WHERE what LIKE '%1%'")
            .await,
        2
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn failures_are_tried_again_cancelled_and_replayed() {
    let world = world("failed").await;
    let queue = async |more: &str| {
        world
            .admin
            .post(
                &format!("/functions/v1/count?queue=1{more}"),
                json!({"fail": true}),
            )
            .await
            .json()["id"]
            .as_str()
            .unwrap()
            .to_owned()
    };
    let (tried, once, later) = (
        queue("&retries=3").await,
        queue("&retries=0").await,
        queue("&delay=3600").await,
    );
    let run = world
        .until(
            &format!("/functions/v1/manage/runs/{once}"),
            20,
            state("failed"),
        )
        .await;
    assert!(run["error"].as_str().unwrap().contains("not now"));
    world
        .until(&format!("/functions/v1/manage/runs/{tried}"), 20, |r| {
            r["state"] == "waiting" && r["attempts"] == 1
        })
        .await;
    for id in [&tried, &later] {
        assert_eq!(
            world
                .admin
                .post(
                    &format!("/functions/v1/manage/runs/{id}/cancel"),
                    Value::Null
                )
                .await
                .status,
            200
        );
        assert_eq!(
            world
                .admin
                .post(
                    &format!("/functions/v1/manage/runs/{id}/cancel"),
                    Value::Null
                )
                .await
                .status,
            409
        );
    }
    let replay = async || {
        world
            .admin
            .post(
                "/functions/v1/manage/runs/replay-failed",
                json!({"function": "count"}),
            )
            .await
            .json()
    };
    let (a, b) = tokio::join!(replay(), replay());
    assert_eq!(
        a["count"].as_i64().unwrap() + b["count"].as_i64().unwrap(),
        1,
        "asked twice, run once"
    );
    // one that is running is stopped
    world
        .function(
            "slow",
            "export default () => new Promise((done) => setTimeout(done, 8000))",
            json!({}),
        )
        .await;
    let id = world
        .admin
        .post("/functions/v1/slow?queue=1", json!({}))
        .await
        .json()["id"]
        .as_str()
        .unwrap()
        .to_owned();
    world
        .until(
            &format!("/functions/v1/manage/runs/{id}"),
            20,
            state("running"),
        )
        .await;
    world
        .admin
        .post(
            &format!("/functions/v1/manage/runs/{id}/cancel"),
            Value::Null,
        )
        .await;
    world
        .until("/functions/v1/manage/stats", 3, |s| {
            s["process"]["running"] == 0
        })
        .await;
}

/// As if the server had died while running it: the job is locked by nobody.
#[tokio::test(flavor = "multi_thread")]
async fn a_job_whose_server_died_runs_again() {
    let world = world("died").await;
    world.sql("INSERT INTO pb.jobs (id, kind, target, payload, state, attempts, max_attempts, locked_until) VALUES ('dead', 'function', 'count', '{\"data\": {\"n\": 7}}', 'running', 1, 5, now() - interval '1 second'),
        ('worn', 'function', 'count', '{\"data\": {\"n\": 8}}', 'running', 5, 5, now() - interval '1 second'), ('held', 'function', 'count', '{\"data\": {\"n\": 9}}', 'running', 1, 5, now() + interval '1 hour')").await;
    let run = world
        .until("/functions/v1/manage/runs/dead", 20, state("done"))
        .await;
    assert_eq!(run["attempts"], 2);
    world
        .until("/functions/v1/manage/runs/worn", 20, state("failed"))
        .await;
    assert_eq!(world.number("SELECT count(*) FROM ran").await, 1);
}

#[tokio::test(flavor = "multi_thread")]
async fn events_start_functions_once_with_two_servers() {
    let world = world("events").await;
    let other = world.beside().await;
    let at = "/functions/v1/manage/functions/count/triggers";
    assert_eq!(
        world
            .admin
            .post(at, json!({"kind": "event", "event": "orders.*"}))
            .await
            .status,
        201
    );
    assert_eq!(
        world
            .admin
            .post(at, json!({"kind": "event", "event": "or ders"}))
            .await
            .status,
        400
    );
    tokio::time::sleep(Duration::from_millis(300)).await; // the other server hears of it
    for n in 0..30 {
        Events::emit(
            &world.app.db().await.unwrap(),
            if n % 3 == 0 {
                "users.created"
            } else {
                "orders.created"
            },
            &json!({"n": n}),
            None,
            0,
        )
        .await
        .unwrap();
    }
    // a change nobody rolled back happened; one that was did not
    {
        let mut client = world.app.db().await.unwrap();
        let tx = client.transaction().await.unwrap();
        Events::emit(&tx, "orders.created", &json!({"n": 99}), None, 0)
            .await
            .unwrap();
        tx.rollback().await.unwrap();
    }
    Events::emit(
        &world.app.db().await.unwrap(),
        "orders.created",
        &json!({"n": 100}),
        None,
        6,
    )
    .await
    .unwrap(); // set off by functions too many times over
    world.app.events.wake();
    other.app.events.wake();
    world
        .until(
            "/functions/v1/manage/runs?state=done&started_by=orders.created",
            40,
            |r| r["total"] == 20,
        )
        .await;
    tokio::time::sleep(Duration::from_millis(1200)).await;
    assert_eq!(
        (
            world.number("SELECT count(*) FROM ran").await,
            world.number("SELECT count(DISTINCT what) FROM ran").await
        ),
        (20, 20)
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn schedules_run_once_even_when_late_and_with_two_servers() {
    let world = world("schedules").await;
    let _other = world.beside().await;
    let at = "/functions/v1/manage/functions/count/triggers";
    for wrong in [
        json!({"kind": "schedule"}),
        json!({"cron": "x"}),
        json!({"every": 1}),
        json!({"every": "5y"}),
        json!({"cron": "0 9 * * *", "timezone": "Mars"}),
        json!({"cron": "0 9 * * *", "every": 60}),
    ] {
        assert_eq!(
            world.admin.post(at, wrong.clone()).await.status,
            400,
            "{wrong}"
        );
    }
    let made = world
        .admin
        .post(at, json!({"kind": "schedule", "every": "1h"}))
        .await
        .json();
    assert_eq!(made["every"], "1h");
    let id = made["id"].as_str().unwrap();
    // both servers were off for five hours
    world
        .sql("UPDATE fn.triggers SET next_at = now() - interval '5 hours'")
        .await;
    let done = world
        .until("/functions/v1/manage/schedules", 20, |s| {
            s["data"][0]["last_run"]["state"] == "done"
        })
        .await;
    assert!(
        done["data"][0]["next_at"]
            .as_str()
            .unwrap()
            .parse::<chrono::DateTime<chrono::Utc>>()
            .unwrap()
            > chrono::Utc::now()
    );
    tokio::time::sleep(Duration::from_millis(2500)).await;
    assert_eq!(world.number("SELECT count(*) FROM ran").await, 1);
    // its last run is still going
    world.sql("UPDATE pb.jobs SET state = 'running', locked_until = now() + interval '1 hour'; UPDATE fn.triggers SET next_at = now()").await;
    tokio::time::sleep(Duration::from_millis(2500)).await;
    assert_eq!(world.number("SELECT count(*) FROM pb.jobs").await, 1);
    assert_eq!(
        world
            .admin
            .post(&format!("{at}/{id}/run"), Value::Null)
            .await
            .status,
        202
    );
    assert_eq!(
        world
            .admin
            .ask("PATCH", &format!("{at}/{id}"), json!({"enabled": false}))
            .await
            .json()["next_at"],
        Value::Null
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_function_puts_work_off() {
    let world = world("later").await;
    world.function("start", "export default async (req: Request, ctx: any) => [await ctx.queue('count', { n: 1 }, { key: 'k', retries: 1 }), await ctx.queue('count', { n: 1 }, { key: 'k' }), await ctx.queue('none', {}).catch((e: any) => e.message)]", json!({})).await;
    let said = world.call("start", json!({})).await.1;
    assert_eq!(said[0], said[1]);
    assert!(said[2].as_str().unwrap().contains("no function"), "{said}");
    let run = world
        .until(
            &format!("/functions/v1/manage/runs/{}", said[0].as_str().unwrap()),
            20,
            state("done"),
        )
        .await;
    assert_eq!(run["max_attempts"], 2);
}
