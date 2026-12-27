//! Reads what to do from the first argument. What it does is in the library.

use engine::settings::Settings;
use pawabase::{engine, functions, server};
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
    engine::crypto::choose_tls();
    tokio::runtime::Builder::new_multi_thread().enable_all().build()?.block_on(run_command())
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
    let lines = tracing_subscriber::fmt::layer().with_target(false).with_writer(std::io::stderr);
    let start = tracing_subscriber::registry().with(filter).with(server::program_log::Kept);
    if std::env::var("LOG_FORMAT").is_ok_and(|format| format == "json") {
        start.with(lines.json()).init();
    } else {
        start.with(lines).init();
    }
}
