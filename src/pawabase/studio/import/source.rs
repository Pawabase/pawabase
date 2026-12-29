//! Reaching a Supabase project's database, and only that: it is asked and never changed.

use std::{net::IpAddr, time::Duration};

use ax1s_db::Db;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::engine::{Error, Result, net};

/// The schemas that are Supabase's own.
const THEIRS: [&str; 17] = [
    "auth",
    "storage",
    "realtime",
    "supabase_functions",
    "extensions",
    "graphql",
    "graphql_public",
    "pgbouncer",
    "pgsodium",
    "pgsodium_masks",
    "vault",
    "net",
    "cron",
    "supabase_migrations",
    "_realtime",
    "_analytics",
    "information_schema",
];

/// What opens the project. Kept sealed, and erased when the move is done.
#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Keys {
    pub database_url: String,
    /// The certificate authority of the database, as PEM. Supabase signs with one of its own.
    pub certificate: String,
    pub project_url: String,
    pub service_role_key: String,
    pub access_token: String,
    pub schemas: Vec<String>,
}

fn wrong(text: impl Into<String>) -> Error {
    Error::invalid(text.into()).code("import_source")
}

impl Keys {
    pub fn read(given: &Value) -> Result<Self> {
        let mut keys: Self = serde_json::from_value(given.clone())
            .map_err(|_| wrong("The project's details could not be read."))?;
        for text in [
            &mut keys.database_url,
            &mut keys.project_url,
            &mut keys.service_role_key,
            &mut keys.access_token,
        ] {
            *text = text.trim().to_owned();
        }
        keys.project_url = keys.project_url.trim_end_matches('/').to_owned();
        if keys.schemas.is_empty() {
            keys.schemas = vec!["public".into()];
        }
        if let Some(theirs) = keys
            .schemas
            .iter()
            .find(|name| THEIRS.contains(&name.as_str()) || name.starts_with("pg_"))
        {
            return Err(wrong(format!("The schema {theirs} is Supabase's own and is not moved.")));
        }
        if !(keys.project_url.is_empty()
            || keys.project_url.starts_with("https://")
            || keys.project_url.starts_with("http://"))
        {
            return Err(wrong("The project URL starts with https://."));
        }
        Ok(keys)
    }

    pub fn has_files(&self) -> bool {
        !self.project_url.is_empty() && !self.service_role_key.is_empty()
    }

    fn url(&self) -> Result<url::Url> {
        let url = url::Url::parse(&self.database_url)
            .ok()
            .filter(|url| matches!(url.scheme(), "postgres" | "postgresql"))
            .filter(|url| url.host_str().is_some())
            .ok_or_else(|| {
                wrong("The connection string looks like postgresql://postgres:…@…/postgres.")
            })?;
        Ok(url)
    }

    /// The project's own name at Supabase, or the host of its database.
    pub fn project(&self) -> String {
        let Ok(url) = self.url() else { return String::new() };
        let host = url.host_str().unwrap_or_default();
        let known =
            |name: &str| name.len() == 20 && name.bytes().all(|b| b.is_ascii_alphanumeric());
        let from_host = host.strip_prefix("db.").and_then(|rest| rest.split('.').next());
        let from_user = url.username().strip_prefix("postgres.");
        from_host.or(from_user).filter(|name| known(name)).unwrap_or(host).to_owned()
    }

    /// Connects. `private` allows this machine and its network, for development.
    pub async fn connect(&self, private: bool) -> Result<Db> {
        let mut url = self.url()?;
        let host = url.host_str().unwrap_or_default().trim_matches(['[', ']']).to_owned();
        let port = url.port().unwrap_or(5432);
        let found: Vec<IpAddr> = tokio::net::lookup_host((host.as_str(), port))
            .await
            .map_err(|_| wrong(format!("There is no server called {host}.")))?
            .map(|address| address.ip())
            .collect();
        let at = found
            .iter()
            .copied()
            .find(|ip| private || net::is_public(*ip))
            .ok_or_else(|| wrong("The database must be on the open internet."))?;
        // only what is said here: a setting in the address could name a file of this server
        let encrypted = !(private && url.query().is_some_and(|q| q.contains("sslmode=disable")));
        url.set_query(None);
        // the address that was judged is the one that is used
        url.query_pairs_mut().append_pair("hostaddr", &at.to_string());
        let mut address =
            format!("{url}&sslmode={}", if encrypted { "require" } else { "disable" });
        let file = std::env::temp_dir().join(format!("pawabase-{}.pem", crate::engine::id()));
        if !self.certificate.trim().is_empty() {
            tokio::fs::write(&file, &self.certificate).await.map_err(Error::internal)?;
            address.push_str(&format!("&sslrootcert={}", file.display()));
        }
        let connected = Db::options(address)
            .connections(2)
            .timeout("4m")
            .wait("20s")
            .setting("search_path", "pg_catalog")
            .setting("timezone", "UTC")
            .setting("default_transaction_read_only", "on")
            .connect()
            .await;
        let _ = tokio::fs::remove_file(&file).await;
        connected.map_err(|error| refused(&host, at, &format!("{error:?}")))
    }
}

/// Why it did not connect, for whoever pasted the address.
fn refused(host: &str, at: IpAddr, error: &str) -> Error {
    let text = error.to_lowercase();
    let why = if text.contains("certificate") {
        "its certificate is not known here. Paste it: Project settings, Database, SSL certificate"
    } else if text.contains("password") || text.contains("authentication") {
        "the password was not accepted"
    } else if text.contains("tenant") || text.contains("not found") {
        "Supabase knows no project with that user name"
    } else if at.is_ipv6() {
        "this server may not reach IPv6. Use the string called \"Session pooler\""
    } else {
        "it did not answer. A paused project has to be started first"
    };
    tracing::info!(host, error, "an import's database could not be reached");
    wrong(format!("Could not connect to {host}: {why}.")).details(json!({"host": host}))
}

/// Asks addresses of Supabase: its files, and its settings.
pub fn client(private: bool) -> reqwest::Client {
    net::public_client(private, Duration::from_secs(200))
}
