//! Pawabase: one program beside Postgres. As `pawabase` it is Core, which answers every request; it starts itself again as `pawabase functions` for Spin.

mod control;
mod edge;
mod hooks;
mod kept;
mod log;
mod numbers;
mod pages;
mod serve;
#[cfg(test)] mod tests;

use kernel::{App, settings::Settings};
use tracing_subscriber::{EnvFilter, layer::SubscriberExt, util::SubscriberInitExt};

#[cfg(not(target_env = "msvc"))]
#[global_allocator]
static MEMORY: tikv_jemallocator::Jemalloc = tikv_jemallocator::Jemalloc;

fn main() -> anyhow::Result<()> {
    let filter = EnvFilter::try_from_env("LOG").unwrap_or_else(|_| EnvFilter::new("info,wasmtime=warn,spin=warn,h2=warn,rustls=warn"));
    let lines = tracing_subscriber::fmt::layer().with_target(false).with_writer(std::io::stderr);
    let start = tracing_subscriber::registry().with(filter).with(kept::Kept);
    if std::env::var("LOG_FORMAT").is_ok_and(|f| f == "json") { start.with(lines.json()).init(); } else { start.with(lines).init(); }
    // more than one of these is linked in; say which
    let _ = rustls::crypto::ring::default_provider().install_default();
    let work = async {
        match std::env::args().nth(1).as_deref() {
            None | Some("serve") => serve::run(Settings::from_env()?).await,
            // started by Core, never by hand
            Some("functions") => functions::process::main(functions::process::Settings::read()?).await,
            Some("health") => serve::health(&Settings::from_env()?).await,
            Some("version") => { println!("{}", env!("CARGO_PKG_VERSION")); Ok(()) }
            Some(other) => anyhow::bail!("there is no command \"{other}\": serve, health or version"),
        }
    };
    tokio::runtime::Builder::new_multi_thread().enable_all().build()?.block_on(work)
}
/// The parts' changes to the database, in the order they run.
const MIGRATIONS: &[kernel::db::Migrations] = &[control::MIGRATIONS, tablo::MIGRATIONS, realtime::MIGRATIONS, files::MIGRATIONS, auth::MIGRATIONS, functions::MIGRATIONS, mail::MIGRATIONS, studio::MIGRATIONS];
async fn parts(app: &std::sync::Arc<App>) -> anyhow::Result<axum::Router<std::sync::Arc<App>>> {
    let functions = functions::install(app).await?;
    hooks::connect(app);
    Ok(axum::Router::new().merge(control::routes()).merge(tablo::install(app).await?).merge(realtime::install(app).await?).merge(files::install(app).await?)
        .merge(auth::install(app).await?).merge(functions).merge(mail::install(app).await?).merge(studio::routes()))
}
