//! What every request shares, and what keeps running beside them.
//!
//! There is one [`App`], made when the server starts. What the whole project agrees on (its keys,
//! its tables, its policies) is held in memory, so that answering a request asks the database for
//! nothing but the answer. When one of these changes, [`App::changed`] reads it again here and
//! tells the other servers of the same project to do so too.

mod audit;
mod listen;
mod stored;

use std::{
    any::{Any, TypeId},
    collections::HashMap,
    sync::{Arc, OnceLock, RwLock},
    time::Duration,
};

use anyhow::Result;
use arc_swap::ArcSwap;
use axum::Router;
use deadpool_postgres::{Object, Pool};
use tokio::sync::broadcast;

use crate::{
    Error,
    catalog::Catalog,
    crypto::Seal,
    db::{self, Migrations},
    events::Events,
    jobs::Jobs,
    keys::Keys,
    limits::Limits,
    settings::Settings,
};

pub use audit::audit;

/// The Postgres channel servers of one project tell each other things on.
const CHANNEL: &str = "pb_config";
/// How many words of news wait for a slow listener before it misses some.
const NEWS_HELD: usize = 256;

pub struct App {
    pub settings: Settings,
    /// Connections as the owner of the database. Take one with [`App::db`].
    pub pool: Pool,
    /// For SQL someone wrote, in Studio or a function: the project's own tables, nothing of ours.
    pub sql: Pool,
    pub seal: Seal,
    pub limits: Limits,
    pub events: Events,
    pub jobs: Jobs,
    /// For services we chose ourselves. For addresses people gave us, use [`crate::net`].
    pub http: reqwest::Client,
    keys: ArcSwap<Keys>,
    catalog: ArcSwap<Catalog>,
    /// Every address, for a function that asks the project for something from inside.
    pub router: OnceLock<Router>,
    /// What one part tells itself on every server of the project ([`App::tell`]).
    ///
    /// An empty word means the connection was lost and some may have been missed: whoever listens
    /// should read everything again.
    pub news: broadcast::Sender<String>,
    shared: RwLock<HashMap<TypeId, Arc<dyn Any + Send + Sync>>>,
}

/// What may change while running.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Changed {
    /// Keys, sessions that were ended, and who may call the project at all.
    Keys,
    /// Tables, their settings and the policies.
    Catalog,
}

impl Changed {
    /// How it is called on the channel.
    fn word(self) -> &'static str {
        match self {
            Self::Keys => "keys",
            Self::Catalog => "catalog",
        }
    }
}

impl App {
    /// Changes the database where needed and reads what it holds.
    ///
    /// `parts` are the other parts' migrations, in the order they run. Nothing works beside the
    /// requests yet: call [`App::work`] once every part is installed.
    pub async fn open(settings: Settings, parts: &[Migrations]) -> Result<Arc<Self>> {
        let all: Vec<Migrations> = std::iter::once(db::MIGRATIONS)
            .chain(parts.iter().copied())
            .collect();
        db::migrate(&settings, &all).await?;

        let pool = db::pool(&settings)?;
        let seal = Seal::new(&settings.secret);
        let client = pool.get().await?;
        Keys::first(&client, &seal, &settings).await?;
        let keys = Keys::load(&client, &seal).await?;
        let catalog = Catalog::load(&client).await?;
        drop(client);

        let sql = db::sql_pool(&settings)?;
        db::open_sql(&pool, &sql, &settings).await?;
        let http = reqwest::Client::builder()
            .use_rustls_tls()
            .connect_timeout(Duration::from_secs(5))
            .timeout(Duration::from_secs(30))
            .redirect(reqwest::redirect::Policy::none())
            .user_agent("Pawabase/1")
            .build()?;
        // Half the connections are always left for requests.
        let at_once = (settings.functions.at_once / 2).max(2);
        Ok(Arc::new(Self {
            pool,
            sql,
            seal,
            http,
            limits: Limits::default(),
            events: Events::default(),
            jobs: Jobs::new(at_once),
            keys: ArcSwap::from_pointee(keys),
            catalog: ArcSwap::from_pointee(catalog),
            router: OnceLock::new(),
            news: broadcast::channel(NEWS_HELD).0,
            shared: RwLock::default(),
            settings,
        }))
    }

    /// A connection to the database. When all are taken this waits, and gives up with a 503.
    pub async fn db(&self) -> crate::Result<Object> {
        let client = self.pool.get().await?;
        db::tidy(&client);
        Ok(client)
    }

    /// The keys as they are now. Whoever holds them does not see later changes.
    pub fn keys(&self) -> Arc<Keys> {
        self.keys.load_full()
    }

    /// The tables and policies as they are now. Whoever holds them does not see later changes, so
    /// one request sees one state from its beginning to its end.
    pub fn catalog(&self) -> Arc<Catalog> {
        self.catalog.load_full()
    }

    /// Reads something again here, and tells other servers of this project to.
    ///
    /// Call it after the change is committed.
    pub async fn changed(&self, what: Changed) -> crate::Result<()> {
        self.read_again(what).await?;
        self.notify(what.word()).await
    }

    /// Says that something of a part changed, as `part` or `part:what`.
    ///
    /// Heard on [`App::news`], here at once and by the other servers a moment later.
    pub async fn tell(&self, word: &str) -> crate::Result<()> {
        let _ = self.news.send(word.to_owned());
        self.notify(word).await
    }

    async fn notify(&self, word: &str) -> crate::Result<()> {
        self.db()
            .await?
            .execute("SELECT pg_notify($1, $2)", &[&CHANNEL, &word])
            .await?;
        Ok(())
    }

    async fn read_again(&self, what: Changed) -> crate::Result<()> {
        let client = self.db().await?;
        match what {
            Changed::Keys => {
                let keys = Keys::load(&client, &self.seal)
                    .await
                    .map_err(Error::internal)?;
                self.keys.store(Arc::new(keys));
            }
            Changed::Catalog => {
                let catalog = Catalog::load(&client).await.map_err(Error::internal)?;
                self.catalog.store(Arc::new(catalog));
            }
        }
        Ok(())
    }

    /// Keeps what a part holds in memory for all its handlers. There is one of each type; sharing
    /// another takes its place.
    pub fn share<T: Any + Send + Sync>(&self, value: Arc<T>) {
        self.shared
            .write()
            .unwrap_or_else(|error| error.into_inner())
            .insert(TypeId::of::<T>(), value);
    }

    /// What was given to [`App::share`]. `None` when the part that shares it is not installed.
    pub fn shared<T: Any + Send + Sync>(&self) -> Option<Arc<T>> {
        self.shared
            .read()
            .unwrap_or_else(|error| error.into_inner())
            .get(&TypeId::of::<T>())
            .cloned()?
            .downcast()
            .ok()
    }
}
