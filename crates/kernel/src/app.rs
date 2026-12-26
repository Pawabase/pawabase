//! What every request shares, and what keeps running beside them.

use std::{any::{Any, TypeId}, collections::HashMap, sync::{Arc, OnceLock, RwLock}, time::Duration};
use anyhow::{Context, Result};
use arc_swap::ArcSwap;
use axum::Router;
use deadpool_postgres::{GenericClient, Object, Pool};
use futures::{StreamExt, stream};
use serde_json::Value;
use tokio::sync::broadcast;
use tokio_postgres::{AsyncMessage, NoTls, config::SslMode};
use crate::{Error, catalog::Catalog, crypto::Seal, db::{self, Migrations}, events::Events, jobs::Jobs, keys::Keys, limits::Limits, settings::Settings};

const CHANNEL: &str = "pb_config";

pub struct App {
    pub settings: Settings,
    pub pool: Pool,
    /// For SQL someone wrote, in Studio or a function: the project's own tables and nothing of ours.
    pub sql: Pool,
    pub seal: Seal,
    pub limits: Limits,
    pub events: Events,
    pub jobs: Jobs,
    pub http: reqwest::Client,
    keys: ArcSwap<Keys>,
    catalog: ArcSwap<Catalog>,
    /// Every address, for a function that asks the project for something from inside.
    pub router: OnceLock<Router>,
    /// What one part tells itself on every server of the project ([`App::tell`]). An empty word: the line was lost, some may have been missed.
    pub news: broadcast::Sender<String>,
    shared: RwLock<HashMap<TypeId, Arc<dyn Any + Send + Sync>>>,
}
/// What may change while running.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Changed { Keys, Catalog }

impl App {
    /// Changes the database where needed and reads what it holds. `parts` are the other parts' migrations.
    pub async fn open(settings: Settings, parts: &[Migrations]) -> Result<Arc<Self>> {
        let all: Vec<Migrations> = std::iter::once(db::MIGRATIONS).chain(parts.iter().copied()).collect();
        db::migrate(&settings, &all).await?;
        let (pool, seal) = (db::pool(&settings)?, Seal::new(&settings.secret));
        let client = pool.get().await?;
        Keys::first(&client, &seal, &settings).await?;
        let (keys, catalog) = (Keys::load(&client, &seal).await?, Catalog::load(&client).await?);
        drop(client);
        let sql = db::sql_pool(&settings)?;
        db::open_sql(&pool, &sql, &settings).await?;
        let http = reqwest::Client::builder().use_rustls_tls().connect_timeout(Duration::from_secs(5)).timeout(Duration::from_secs(30)).redirect(reqwest::redirect::Policy::none()).user_agent("Pawabase/1").build()?;
        // half the connections are always left for requests
        let at_once = (settings.functions.at_once / 2).max(2);
        Ok(Arc::new(Self { pool, sql, seal, http, limits: Limits::default(), events: Events::default(), jobs: Jobs::new(at_once), keys: ArcSwap::from_pointee(keys), catalog: ArcSwap::from_pointee(catalog), router: OnceLock::new(), news: broadcast::channel(256).0, shared: RwLock::default(), settings }))
    }
    pub async fn db(&self) -> crate::Result<Object> { let client = self.pool.get().await?; db::tidy(&client); Ok(client) }
    pub fn keys(&self) -> Arc<Keys> { self.keys.load_full() }
    pub fn catalog(&self) -> Arc<Catalog> { self.catalog.load_full() }

    /// Reads something again here, and tells other servers of this project to.
    pub async fn changed(&self, what: Changed) -> crate::Result<()> {
        self.read_again(what).await?;
        self.db().await?.execute("SELECT pg_notify($1, $2)", &[&CHANNEL, &match what { Changed::Keys => "keys", Changed::Catalog => "catalog" }]).await?;
        Ok(())
    }
    /// Something a part changed: `part:what`. Heard here at once, and by the other servers.
    pub async fn tell(&self, word: &str) -> crate::Result<()> {
        let _ = self.news.send(word.to_owned());
        self.db().await?.execute("SELECT pg_notify($1, $2)", &[&CHANNEL, &word]).await?;
        Ok(())
    }
    /// What a part holds in memory for all its handlers, by its type.
    pub fn share<T: Any + Send + Sync>(&self, value: Arc<T>) { self.shared.write().unwrap_or_else(|e| e.into_inner()).insert(TypeId::of::<T>(), value); }
    pub fn shared<T: Any + Send + Sync>(&self) -> Option<Arc<T>> { self.shared.read().unwrap_or_else(|e| e.into_inner()).get(&TypeId::of::<T>()).cloned()?.downcast().ok() }
    async fn read_again(&self, what: Changed) -> crate::Result<()> {
        let client = self.db().await?;
        match what {
            Changed::Keys => self.keys.store(Arc::new(Keys::load(&client, &self.seal).await.map_err(Error::internal)?)),
            Changed::Catalog => self.catalog.store(Arc::new(Catalog::load(&client).await.map_err(Error::internal)?)),
        }
        Ok(())
    }
    /// Ends sessions now: their tokens stop working everywhere, not only when they run out.
    pub async fn end_sessions(&self, sessions: &[String], token_seconds: i64) -> crate::Result<()> {
        if sessions.is_empty() { return Ok(()); }
        self.db().await?.execute("INSERT INTO pb.revoked (session, until) SELECT s, now() + make_interval(secs => $2) FROM unnest($1::text[]) s ON CONFLICT (session) DO NOTHING", &[&sessions, &((token_seconds + 60) as f64)]).await?;
        self.changed(Changed::Keys).await
    }

    pub async fn setting(&self, name: &str) -> crate::Result<Option<Value>> { Ok(self.db().await?.query_opt("SELECT value FROM pb.settings WHERE name = $1", &[&name]).await?.map(|r| r.get(0))) }
    /// One of the project's secrets: what functions read as values. Studio writes `secret://NAME` where one stands for a password.
    pub async fn secret(&self, name: &str) -> crate::Result<Option<String>> {
        let Some(row) = self.db().await?.query_opt("SELECT sealed FROM fn.env WHERE name = $1", &[&name]).await? else { return Ok(None) };
        Ok(Some(String::from_utf8_lossy(&self.seal.open(&format!("value {name}"), row.get(0)).map_err(Error::internal)?).into_owned()))
    }
    pub async fn set_setting(&self, name: &str, value: &Value) -> crate::Result<()> {
        self.db().await?.execute("INSERT INTO pb.settings (name, value) VALUES ($1, $2) ON CONFLICT (name) DO UPDATE SET value = excluded.value, updated_at = now()", &[&name, value]).await?;
        Ok(())
    }

    /// Events, the queue, the clock and news from other servers. Runs until the program ends.
    pub fn work(self: &Arc<Self>) {
        tokio::spawn(Events::run(self.clone()));
        tokio::spawn(Jobs::run(self.clone()));
        let app = self.clone();
        tokio::spawn(async move {
            loop {
                if let Err(error) = app.hear().await { tracing::warn!(error = %format!("{error:#}"), "lost the line to the database; trying again"); }
                tokio::time::sleep(Duration::from_secs(2)).await;
            }
        });
        let app = self.clone();
        tokio::spawn(async move { loop { tokio::time::sleep(Duration::from_secs(600)).await; if let Err(error) = Jobs::sweep(&app).await { tracing::warn!(error = %format!("{error:#}"), "could not tidy up"); } } });
    }
    async fn hear(&self) -> Result<()> {
        let config = db::config(&self.settings, None)?;
        macro_rules! listen { ($tls:expr) => {{
            let (client, mut line) = config.connect($tls).await.context("listening")?;
            let mut news = stream::poll_fn(move |cx| line.poll_message(cx));
            // the line only moves while it is read
            {
                let ask = client.batch_execute("LISTEN pb_config");
                tokio::pin!(ask);
                loop { tokio::select! { done = &mut ask => { done?; break } _ = news.next() => {} } }
            }
            for what in [Changed::Keys, Changed::Catalog] { self.read_again(what).await?; } // what was missed before
            let _ = self.news.send(String::new());
            while let Some(message) = news.next().await {
                if let AsyncMessage::Notification(n) = message? {
                    match n.payload() { "keys" => self.read_again(Changed::Keys).await?, "catalog" => self.read_again(Changed::Catalog).await?, word => { let _ = self.news.send(word.to_owned()); } }
                }
            }
            drop(client);
        }}}
        if config.get_ssl_mode() == SslMode::Require { listen!(db::tls()) } else { listen!(NoTls) }
        anyhow::bail!("the database closed it")
    }
}
/// Writes down who changed what.
pub async fn audit(client: &impl GenericClient, ctx: &crate::Ctx, action: &str, target: &str, details: Value) -> crate::Result<()> {
    crate::trace::say(crate::trace::Line { action: Some(action.into()), fields: serde_json::json!({"target": target, "by": ctx.actor(), "details": &details}), ..crate::trace::line("control", "info", format!("{action} {target}")) });
    client.execute("INSERT INTO pb.audit (actor, action, target, details, ip) VALUES ($1, $2, $3, $4, $5)", &[&ctx.actor(), &action, &target, &details, &ctx.ip]).await?;
    Ok(())
}
