//! Settings, read once from the environment when the server starts.
//!
//! What can be changed while it runs is not here but in the database: see
//! [`App::setting`](crate::engine::App::setting). `environment` reads these, with what each one is when
//! nothing is set.

mod environment;

use std::{net::SocketAddr, path::PathBuf, time::Duration};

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
    /// Keys to use instead of making the first ones.
    pub publishable_key: Option<String>,
    pub secret_key: Option<String>,
    /// The first person who can sign in to Studio.
    pub admin_email: Option<String>,
    pub admin_password: Option<String>,
    /// Pawabase Cloud's keys for this project, `name:public key`: who shows a token signed with one
    /// is let into Studio. None on your own server.
    pub cloud_keys: Vec<String>,
    /// Which websites may ask from a browser.
    pub allowed_origins: Vec<String>,
    /// Proxies in front whose `X-Forwarded-For` is believed.
    pub trusted_proxies: usize,
    /// The most requests from one address in a minute. 0: no limit.
    pub rate_per_minute: u32,
    /// The largest request body, in bytes.
    pub max_body: usize,
    /// Studio, built. Without it there is none.
    pub studio: PathBuf,
    pub functions: Functions,
    pub storage: Storage,
    pub smtp_url: Option<String>,
    pub mail_from: Option<String>,
    /// Who knows leaked passwords, as Have I Been Pwned answers.
    pub leaked_passwords_url: String,
    /// Asked instead of the captcha provider itself, for a network that only lets a proxy out.
    pub captcha_verify_url: Option<String>,
    /// Who is asked for DNS records; empty for whom the computer asks.
    pub dns_servers: Vec<std::net::SocketAddr>,
}

#[derive(Clone, Debug)]
pub struct Functions {
    pub on: bool,
    /// The most memory one may use, in bytes.
    pub memory: usize,
    /// The longest one may run.
    pub time: Duration,
    /// How many may run at the same moment.
    pub at_once: usize,
    /// Whether they may ask addresses that are not on the open internet, for development.
    pub private_network: bool,
    /// The WebAssembly program they run in (`runners/javascript/`).
    pub runner: PathBuf,
    pub esbuild: PathBuf,
}

/// A bucket to keep files in. Without one they are kept in [`Settings::data`].
#[derive(Clone, Debug, Default)]
pub struct Storage {
    pub bucket: Option<String>,
    pub region: String,
    /// For anything that speaks S3 and is not Amazon's.
    pub endpoint: Option<String>,
    pub access_key: Option<String>,
    pub secret_key: Option<String>,
    /// Put in front of every file's name.
    pub prefix: String,
}
