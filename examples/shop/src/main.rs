//! Every package in one small program: users, a welcome message in the background, a count that is
//! cached, and a clean-up every hour.
//!
//! ```sh
//! cargo run -p shop                                             # SQLite, in shop.sqlite
//! DATABASE_URL=postgres://localhost/shop cargo run -p shop      # or Postgres, or mysql://…
//!
//! curl localhost:3000/users -H 'content-type: application/json' \
//!     -d '{ "name": "Ada", "email": "ada@example.com" }'
//! curl localhost:3000/users/1
//! ```

use ax1s_cache::Cache;
use ax1s_db::{Db, Row, sql};
use ax1s_http::{App, Json, Path, Result, Routes, Status, Use, Valid};
use ax1s_middleware::{Compress, Cors, Limit, Log, RequestId, Secure, Timeout};
use ax1s_migrate::migrations;
use ax1s_queue::{Job, Queue, Task, Worker};
use ax1s_scheduler::Scheduler;
use ax1s_validate::Validate;
use serde::{Deserialize, Serialize};
use std::env;

#[derive(Deserialize, Validate)]
struct NewUser {
    #[check(len(2..=50))]
    name: String,

    #[check(email)]
    email: String,
}

#[derive(Serialize, Deserialize, Row)]
struct User {
    id: i64,
    name: String,
    email: String,
}

#[derive(Serialize, Deserialize, Job)]
struct Welcome {
    user: i64,
}

fn users() -> Routes {
    Routes::new().get("/", count).post("/", create).get("/{id}", show)
}

async fn show(Path(id): Path<i64>, Use(db): Use<Db>) -> Result<Json<User>> {
    Ok(Json(db.one(sql!("select * from users where id = {id}")).await?))
}

async fn count(Use(db): Use<Db>, Use(cache): Use<Cache>) -> Result<Json<i64>> {
    let load = async || db.value::<i64>(sql!("select count(*) from users")).await;
    Ok(Json(cache.get_or("users", load).await?))
}

/// The user and the job are saved together, or not at all.
async fn create(
    Use(db): Use<Db>,
    Use(queue): Use<Queue>,
    Use(cache): Use<Cache>,
    Valid(new): Valid<NewUser>,
) -> Result<(Status, Json<User>)> {
    let NewUser { name, email } = new;
    let id = db
        .transaction(async |tx| {
            tx.run(sql!("insert into users (name, email) values ({name}, {email})")).await?;
            let id = tx.value::<i64>(sql!("select id from users where email = {email}")).await?;
            queue.push(Welcome { user: id }).within(&tx).await?;
            Ok(id)
        })
        .await?;
    cache.remove("users").await?;
    Ok((Status::CREATED, Json(User { id, name, email })))
}

async fn welcome(job: Task<Welcome>) -> Result {
    let id = job.user;
    let user: User = job.get::<Db>()?.one(sql!("select * from users where id = {id}")).await?;
    tracing::info!("welcome, {} <{}>", user.name, user.email);
    Ok(())
}

#[tokio::main]
async fn main() -> Result {
    tracing_subscriber::fmt().with_target(false).init();

    let address = env::var("DATABASE_URL").unwrap_or_else(|_| "sqlite:shop.sqlite".into());
    let db = Db::connect(address).await?;
    migrations!("migrations").up(&db).await?;

    let queue = Queue::db(&db).await?;
    let cache = Cache::memory(10_000).ttl("1m");

    let worker = Worker::new(queue.clone()).with(db.clone()).on(welcome);
    let clock = Scheduler::new().once_across(&db).every("1h", "count users", {
        let db = db.clone();
        move || {
            let db = db.clone();
            async move {
                let count: i64 = db.value(sql!("select count(*) from users")).await?;
                tracing::info!("{count} users");
                Ok(())
            }
        }
    });

    let app = App::new()
        .wrap(RequestId::new())
        .wrap(Log::new())
        .wrap(Cors::new().origin("https://example.com"))
        .wrap(Compress::new())
        .wrap(Secure::new())
        .wrap(Timeout::new("10s"))
        .wrap(Limit::per_minute(600))
        .with(db)
        .with(queue)
        .with(cache)
        .at("/users", users());

    let port = env::var("PORT").unwrap_or_else(|_| "3000".into());
    tokio::try_join!(app.listen(format!("0.0.0.0:{port}")), worker.run(), clock.run())?;
    Ok(())
}
