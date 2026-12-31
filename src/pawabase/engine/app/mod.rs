//! What every request shares, and what keeps running beside them.
//!
//! There is one [`App`], made when the server starts. What the whole project agrees on (its keys,
//! its tables, its policies) is held in memory, so that answering a request asks the database for
//! nothing but the answer. When one of these changes, [`App::changed`] reads it again here and
//! tells the other servers of the same project to do so too.

mod audit;
mod listen;
mod stored;
mod upkeep;

use std::{
    any::{Any, TypeId},
    collections::HashMap,
    sync::{Arc, OnceLock, RwLock},
    time::Duration,
};

use anyhow::Result;
use arc_swap::ArcSwap;
use ax1s_db::{Db, sql};
use tokio::sync::broadcast;

use crate::engine::{
    Error,
    allowance::{Allowance, PLAN},
    catalog::{self, Catalog},
    crypto::Seal,
    db::{self, Migrations},
    events::Events,
    jobs::Jobs,
    keys::Keys,
    limits::Limits,
    people::Keepers,
    settings::Settings,
};

pub use audit::audit;

/// The Postgres channel servers of one project tell each other things on.
const CHANNEL: &str = "pb_config";
/// How many words of news wait for a slow listener before it misses some.
const NEWS_HELD: usize = 256;

pub struct App {
    pub settings: Settings,
    /// The database, as its owner.
    pub db: Db,
    /// For SQL someone wrote, in Studio or a function: the project's own tables, nothing of ours.
    pub sql: Db,
    pub seal: Seal,
    pub limits: Limits,
    /// What the plan allows, and what was used of it.
    pub allowance: Allowance,
    pub events: Events,
    pub jobs: Jobs,
    /// Who keeps something about people.
    pub people: Keepers,
    /// For services we chose ourselves. For addresses people gave us, use [`crate::engine::net`].
    pub http: reqwest::Client,
    keys: ArcSwap<Keys>,
    catalog: ArcSwap<Catalog>,
    /// How the tables looked when the catalog was read.
    mark: ArcSwap<String>,
    /// Every address, for a function that asks the project for something from inside.
    pub router: OnceLock<ax1s_http::App>,
    /// What is done again and again.
    upkeep: upkeep::Upkeep,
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
    /// What the plan allows.
    Plan,
}

impl Changed {
    /// How it is called on the channel.
    fn word(self) -> &'static str {
        match self {
            Self::Keys => "keys",
            Self::Catalog => "catalog",
            Self::Plan => "plan",
        }
    }
}

impl App {
    /// Changes the database where needed and reads what it holds.
    ///
    /// `parts` are the other parts' migrations, in the order they run. Nothing works beside the
    /// requests yet: call [`App::work`] once every part is installed.
    pub async fn open(settings: Settings, parts: &[Migrations]) -> Result<Arc<Self>> {
        let all: Vec<Migrations> =
            std::iter::once(db::MIGRATIONS).chain(parts.iter().copied()).collect();
        db::migrate(&settings, &all).await?;

        let db = db::open(&settings).await?;
        let seal = Seal::new(&settings.secret);
        Keys::first(&db, &seal, &settings).await?;
        let keys = Keys::load(&db, &seal, &settings).await?;
        let (mark, catalog) = read_catalog(&db).await?;

        let sql = db::open_sql(&db, &settings).await?;
        let http = reqwest::Client::builder()
            .use_rustls_tls()
            .connect_timeout(Duration::from_secs(5))
            .timeout(Duration::from_secs(30))
            .redirect(reqwest::redirect::Policy::none())
            .user_agent("Pawabase/1")
            .build()?;
        // Half the connections are always left for requests.
        let at_once = (settings.functions.at_once / 2).max(2);
        let app = Arc::new(Self {
            db,
            sql,
            seal,
            http,
            limits: Limits::default(),
            allowance: Allowance::default(),
            events: Events::default(),
            jobs: Jobs::new(at_once),
            people: Keepers::default(),
            keys: ArcSwap::from_pointee(keys),
            catalog: ArcSwap::from_pointee(catalog),
            mark: ArcSwap::from_pointee(mark),
            router: OnceLock::new(),
            upkeep: Default::default(),
            news: broadcast::channel(NEWS_HELD).0,
            shared: RwLock::default(),
            settings,
        });
        app.read_plan().await.map_err(|error| anyhow::anyhow!("{}", error.message))?;
        Ok(app)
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
    pub async fn changed(&self, what: Changed) -> crate::engine::Result<()> {
        self.read_again(what).await?;
        self.notify(what.word()).await
    }

    /// Reads the tables again when they are not as they were, whoever changed them: `psql`, a
    /// migration tool, another program. Every server asks by itself, so none has to be told.
    pub async fn notice(&self) -> crate::engine::Result<()> {
        if catalog::mark(&self.db).await? != **self.mark.load() {
            self.read_again(Changed::Catalog).await?;
        }
        Ok(())
    }

    /// Says that something of a part changed, as `part` or `part:what`.
    ///
    /// Heard on [`App::news`], here at once and by the other servers a moment later.
    pub async fn tell(&self, word: &str) -> crate::engine::Result<()> {
        let _ = self.news.send(word.to_owned());
        self.notify(word).await
    }

    async fn notify(&self, word: &str) -> crate::engine::Result<()> {
        self.db.run(sql!("SELECT pg_notify({CHANNEL}, {word})")).await?;
        Ok(())
    }

    async fn read_plan(&self) -> crate::engine::Result<()> {
        let kept = self.setting(PLAN).await?.unwrap_or_default();
        self.allowance.set_plan(serde_json::from_value(kept).unwrap_or_default());
        Ok(())
    }

    async fn read_again(&self, what: Changed) -> crate::engine::Result<()> {
        match what {
            Changed::Keys => {
                let keys = Keys::load(&self.db, &self.seal, &self.settings)
                    .await
                    .map_err(Error::internal)?;
                self.keys.store(Arc::new(keys));
            }
            Changed::Catalog => {
                let (mark, catalog) = read_catalog(&self.db).await?;
                self.catalog.store(Arc::new(catalog));
                self.mark.store(Arc::new(mark));
            }
            Changed::Plan => self.read_plan().await?,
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

/// The catalog, and how the tables looked just before it was read: what changes in between is
/// noticed the next time.
async fn read_catalog(db: &Db) -> crate::engine::Result<(String, Catalog)> {
    let mark = catalog::mark(db).await?;
    catalog::follow(db).await?;
    Ok((mark, Catalog::load(db).await?))
}
