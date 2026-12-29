//! Reading the settings from the environment. A variable that is set but empty counts as not set.

use std::{env, fmt::Display, net::SocketAddr, str::FromStr, thread, time::Duration};

use anyhow::{Context, Result, anyhow, bail};

use super::{Functions, Settings, Storage};

/// Moves megabytes to bytes.
const MEGABYTES: usize = 20;

fn text(name: &str) -> Option<String> {
    env::var(name).ok().map(|value| value.trim().to_owned()).filter(|value| !value.is_empty())
}

fn text_or(name: &str, default: &str) -> String {
    text(name).unwrap_or_else(|| default.into())
}

/// Fails for a value that is there and cannot be read: better than quietly using another.
fn read<T>(name: &str, default: T) -> Result<T>
where
    T: FromStr,
    T::Err: Display,
{
    match text(name) {
        None => Ok(default),
        Some(value) => value.parse().map_err(|error| anyhow!("{name}: {error}")),
    }
}

/// Words between commas.
fn list(name: &str) -> Vec<String> {
    let Some(value) = text(name) else {
        return Vec::new();
    };
    value.split(',').map(|part| part.trim().to_owned()).filter(|part| !part.is_empty()).collect()
}

impl Settings {
    /// # Errors
    ///
    /// When `DATABASE_URL` or `PAWABASE_SECRET` is not there, or something cannot be read.
    pub fn from_env() -> Result<Self> {
        let cpus = thread::available_parallelism().map_or(1, |count| count.get());
        let secret = text("PAWABASE_SECRET")
            .context("PAWABASE_SECRET is not set: 32 or more random characters")?;
        if secret.len() < 32 {
            bail!("PAWABASE_SECRET needs 32 or more characters");
        }
        let listen: SocketAddr = read("LISTEN", "0.0.0.0:8000".parse()?)?;
        let public_url = text("PUBLIC_URL")
            .unwrap_or_else(|| format!("http://localhost:{}", listen.port()))
            .trim_end_matches('/')
            .to_owned();
        Ok(Self {
            database_url: text("DATABASE_URL").context("DATABASE_URL is not set")?,
            database_connections: read("DATABASE_CONNECTIONS", (cpus * 4).clamp(6, 24))?,
            statement_timeout: Duration::from_millis(read("STATEMENT_TIMEOUT_MS", 15_000)?),
            listen,
            tls_listen: text("TLS_LISTEN").map(|value| value.parse()).transpose()?,
            tls_cert: text("TLS_CERT").map(Into::into),
            tls_key: text("TLS_KEY").map(Into::into),
            tls_domains: list("TLS_DOMAINS"),
            public_url,
            data: text_or("DATA", "data").into(),
            secret,
            publishable_key: text("PUBLISHABLE_KEY"),
            secret_key: text("SECRET_KEY"),
            admin_email: text("ADMIN_EMAIL"),
            admin_password: text("ADMIN_PASSWORD"),
            cloud_keys: list("CLOUD_KEYS"),
            allowed_origins: list("ALLOWED_ORIGINS"),
            trusted_proxies: read("TRUSTED_PROXIES", 0)?,
            rate_per_minute: read("RATE_PER_MINUTE", 0)?,
            max_body: read("MAX_BODY_MB", 10usize)? << MEGABYTES,
            studio: text_or("STUDIO", "studio/dist/client").into(),
            functions: functions(cpus)?,
            storage: storage(),
            smtp_url: text("SMTP_URL"),
            mail_from: text("MAIL_FROM"),
            leaked_passwords_url: text_or("LEAKED_PASSWORDS_URL", "https://api.pwnedpasswords.com")
                .trim_end_matches('/')
                .to_owned(),
            captcha_verify_url: text("CAPTCHA_VERIFY_URL"),
            dns_servers: list("DNS_SERVERS")
                .iter()
                .map(|one| {
                    one.parse().or_else(|_| one.parse().map(|ip: std::net::IpAddr| (ip, 53).into()))
                })
                .collect::<Result<_, _>>()
                .context("DNS_SERVERS is a list of addresses, like 1.1.1.1")?,
        })
    }
}

fn functions(cpus: usize) -> Result<Functions> {
    Ok(Functions {
        on: read("FUNCTIONS", true)?,
        memory: read("FUNCTIONS_MEMORY_MB", 64usize)? << MEGABYTES,
        time: Duration::from_secs(read("FUNCTIONS_TIMEOUT", 30)?),
        // Most of the time a function waits for something, so more than there are processors.
        at_once: read("FUNCTIONS_AT_ONCE", (cpus * 8).clamp(8, 64))?,
        private_network: read("FUNCTIONS_PRIVATE_NETWORK", false)?,
        runner: text_or("FUNCTIONS_RUNNER", "runners/javascript/runner.wasm").into(),
        esbuild: text_or("ESBUILD", "esbuild").into(),
    })
}

fn storage() -> Storage {
    Storage {
        bucket: text("S3_BUCKET"),
        region: text_or("S3_REGION", "us-east-1"),
        endpoint: text("S3_ENDPOINT"),
        access_key: text("S3_ACCESS_KEY"),
        secret_key: text("S3_SECRET_KEY"),
        prefix: text("S3_PREFIX").unwrap_or_default(),
    }
}
