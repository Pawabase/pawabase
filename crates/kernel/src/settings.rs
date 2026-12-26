//! Settings, read once from the environment.

use std::{net::SocketAddr, path::PathBuf, time::Duration};
use anyhow::{Context, Result, bail};

#[derive(Clone, Debug)]
pub struct Settings {
    /// `postgres://user:password@host:port/name`; the role must own the database.
    pub database_url: String,
    pub database_connections: usize,
    /// How long one statement of a request may take.
    pub statement_timeout: Duration,
    pub listen: SocketAddr,
    /// HTTPS: a certificate of your own, or a domain one is fetched for.
    pub tls_listen: Option<SocketAddr>,
    pub tls_cert: Option<PathBuf>,
    pub tls_key: Option<PathBuf>,
    pub tls_domains: Vec<String>,
    /// The address people reach this project at, without a slash at the end.
    pub public_url: String,
    /// Where files, the prepared runner and certificates are kept.
    pub data: PathBuf,
    /// Everything sealed in the database is sealed with this. Losing it loses them.
    pub secret: String,
    pub publishable_key: Option<String>,
    pub secret_key: Option<String>,
    pub admin_email: Option<String>,
    pub admin_password: Option<String>,
    pub allowed_origins: Vec<String>,
    /// Proxies in front whose `X-Forwarded-For` is believed.
    pub trusted_proxies: usize,
    pub rate_per_minute: u32,
    pub max_body: usize,
    /// Studio, built. Without it there is none.
    pub studio: PathBuf,
    pub functions: Functions,
    pub storage: Storage,
    pub smtp_url: Option<String>,
    pub mail_from: Option<String>,
}
#[derive(Clone, Debug)]
pub struct Functions { pub on: bool, pub memory: usize, pub time: Duration, pub at_once: usize, pub private_network: bool, pub runner: PathBuf, pub esbuild: PathBuf }
#[derive(Clone, Debug, Default)]
pub struct Storage { pub bucket: Option<String>, pub region: String, pub endpoint: Option<String>, pub access_key: Option<String>, pub secret_key: Option<String>, pub prefix: String }

fn text(name: &str) -> Option<String> { std::env::var(name).ok().map(|v| v.trim().to_owned()).filter(|v| !v.is_empty()) }
fn read<T: std::str::FromStr>(name: &str, default: T) -> Result<T> where T::Err: std::fmt::Display {
    match text(name) { None => Ok(default), Some(v) => v.parse().map_err(|e| anyhow::anyhow!("{name}: {e}")) }
}
fn list(name: &str) -> Vec<String> { text(name).map(|v| v.split(',').map(|p| p.trim().to_owned()).filter(|p| !p.is_empty()).collect()).unwrap_or_default() }

impl Settings {
    pub fn from_env() -> Result<Self> {
        let cpus = std::thread::available_parallelism().map_or(1, |n| n.get());
        let secret = text("PAWABASE_SECRET").context("PAWABASE_SECRET is not set: 32 or more random characters")?;
        if secret.len() < 32 { bail!("PAWABASE_SECRET needs 32 or more characters"); }
        let listen: SocketAddr = read("LISTEN", "0.0.0.0:8000".parse()?)?;
        Ok(Self {
            database_url: text("DATABASE_URL").context("DATABASE_URL is not set")?,
            database_connections: read("DATABASE_CONNECTIONS", (cpus * 4).clamp(6, 24))?,
            statement_timeout: Duration::from_millis(read("STATEMENT_TIMEOUT_MS", 15_000)?),
            tls_listen: text("TLS_LISTEN").map(|v| v.parse()).transpose()?,
            tls_cert: text("TLS_CERT").map(Into::into), tls_key: text("TLS_KEY").map(Into::into), tls_domains: list("TLS_DOMAINS"),
            public_url: text("PUBLIC_URL").unwrap_or_else(|| format!("http://localhost:{}", listen.port())).trim_end_matches('/').to_owned(),
            listen,
            data: text("DATA").unwrap_or_else(|| "data".into()).into(),
            secret,
            publishable_key: text("PUBLISHABLE_KEY"), secret_key: text("SECRET_KEY"),
            admin_email: text("ADMIN_EMAIL"), admin_password: text("ADMIN_PASSWORD"),
            allowed_origins: list("ALLOWED_ORIGINS"),
            trusted_proxies: read("TRUSTED_PROXIES", 0)?,
            rate_per_minute: read("RATE_PER_MINUTE", 0)?,
            max_body: read("MAX_BODY_MB", 10usize)? << 20,
            studio: text("STUDIO").unwrap_or_else(|| "studio/dist/client".into()).into(),
            functions: Functions {
                on: read("FUNCTIONS", true)?, memory: read("FUNCTIONS_MEMORY_MB", 64usize)? << 20, time: Duration::from_secs(read("FUNCTIONS_TIMEOUT", 30)?),
                at_once: read("FUNCTIONS_AT_ONCE", (cpus * 8).clamp(8, 64))?, private_network: read("FUNCTIONS_PRIVATE_NETWORK", false)?,
                runner: text("FUNCTIONS_RUNNER").unwrap_or_else(|| "runner/runner.wasm".into()).into(), esbuild: text("ESBUILD").unwrap_or_else(|| "esbuild".into()).into(),
            },
            storage: Storage { bucket: text("S3_BUCKET"), region: text("S3_REGION").unwrap_or_else(|| "us-east-1".into()), endpoint: text("S3_ENDPOINT"),
                access_key: text("S3_ACCESS_KEY"), secret_key: text("S3_SECRET_KEY"), prefix: text("S3_PREFIX").unwrap_or_default() },
            smtp_url: text("SMTP_URL"), mail_from: text("MAIL_FROM"),
        })
    }
}
