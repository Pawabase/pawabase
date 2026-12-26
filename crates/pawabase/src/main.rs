//! Pawabase: one program beside Postgres.
//!
//! The same program does two jobs:
//!
//! - `pawabase` (or `pawabase serve`) is **Core**. It answers every request: data, sign-in,
//!   files, realtime, functions, mail and Studio.
//! - `pawabase functions` holds Spin and runs people's code. Core starts it as a child process, so
//!   a function that takes the runtime down does not take the project down with it.
//!
//! # Where things are
//!
//! | Module          | What it does                                                          |
//! |-----------------|-----------------------------------------------------------------------|
//! | [`assembly`]    | Puts the parts (`auth`, `tablo`, `files` and so on) into one router   |
//! | [`server`]      | Starts, listens, fetches certificates and stops                       |
//! | [`http`]        | What every request passes on its way in, and every answer on its way out |
//! | [`routes`]      | `/control/v1`: the project itself                                     |
//! | [`store`]       | The SQL behind those routes                                           |
//! | [`request_log`] | Writes down requests, their counts and what went wrong                |
//! | [`metrics`]     | Memory, processor and Postgres numbers, and unusual behaviour         |
//! | [`program_log`] | Keeps the program's own warnings where Studio can show them           |
//! | [`hooks`]       | Lets sign-in ask the project's own functions                          |
//!
//! Nothing here knows how a part works inside. This crate is the only one that may use all of them.

mod assembly;
mod hooks;
mod http;
mod metrics;
mod program_log;
mod request_log;
mod routes;
mod server;
mod store;
#[cfg(test)]
mod tests;

use kernel::settings::Settings;
use tracing_subscriber::{EnvFilter, layer::SubscriberExt, util::SubscriberInitExt};

/// What is logged when `LOG` says nothing. The libraries underneath are only heard when something
/// is wrong with them.
const DEFAULT_LOG: &str = "info,wasmtime=warn,spin=warn,h2=warn,rustls=warn";

/// jemalloc gives memory back to the system sooner than the standard allocator, which matters on a
/// small server that is idle most of the time.
#[cfg(not(target_env = "msvc"))]
#[global_allocator]
static MEMORY: tikv_jemallocator::Jemalloc = tikv_jemallocator::Jemalloc;

fn main() -> anyhow::Result<()> {
    start_logging();
    // More than one cryptography library is linked in, so rustls has to be told which one to use.
    let _ = rustls::crypto::ring::default_provider().install_default();
    tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()?
        .block_on(run_command())
}

/// Runs what the first argument asks for. Without one, the server starts.
async fn run_command() -> anyhow::Result<()> {
    match std::env::args().nth(1).as_deref() {
        None | Some("serve") => server::run(Settings::from_env()?).await,
        // Started by Core, never by hand.
        Some("functions") => functions::process::main(functions::process::Settings::read()?).await,
        Some("health") => server::health(&Settings::from_env()?).await,
        Some("version") => {
            println!("{}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        Some(other) => {
            anyhow::bail!("there is no command \"{other}\": serve, health or version")
        }
    }
}

/// Sends log lines to stderr, as text or as JSON (`LOG_FORMAT=json`), and warnings to Studio too.
fn start_logging() {
    let filter = EnvFilter::try_from_env("LOG").unwrap_or_else(|_| EnvFilter::new(DEFAULT_LOG));
    let lines = tracing_subscriber::fmt::layer()
        .with_target(false)
        .with_writer(std::io::stderr);
    let start = tracing_subscriber::registry()
        .with(filter)
        .with(program_log::Kept);
    if std::env::var("LOG_FORMAT").is_ok_and(|format| format == "json") {
        start.with(lines.json()).init();
    } else {
        start.with(lines).init();
    }
}
