//! Buckets: who may do what with their files, and what they take.

use std::{collections::HashMap, sync::Arc, time::{Duration, Instant}};
use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use kernel::{App, Ctx, Error, Result, policy::{Cond, Fields, Params, Policies, Where}};
use serde_json::{Value, json};
use tokio_postgres::Row;
use crate::Files;

/// When a bucket says nothing, and the most any can say. S3 takes no larger file in one piece.
/// What pictures of a bucket may be asked for.
#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Pictures { pub enabled: bool, pub formats: Vec<String>, pub auto_format: bool, pub max_width: u32, pub max_height: u32, pub quality: u8, pub max_output_bytes: u64, pub max_source_bytes: i64, pub max_concurrent: usize, pub timeout_seconds: u64 }
impl Default for Pictures { fn default() -> Self { Self { enabled: true, formats: ["webp", "avif", "jpeg", "png"].map(String::from).to_vec(), auto_format: true, max_width: 4096, max_height: 4096, quality: 80, max_output_bytes: 10 << 20, max_source_bytes: 25 << 20, max_concurrent: 4, timeout_seconds: 10 } } }
impl Pictures {
    pub fn check(&self) -> Result<()> {
        let fine = self.formats.iter().all(|f| ["webp", "avif", "jpeg", "png"].contains(&f.as_str())) && (1..=8192).contains(&self.max_width) && (1..=8192).contains(&self.max_height) && (1..=100).contains(&self.quality)
            && (1..=16).contains(&self.max_concurrent) && (1..=30).contains(&self.timeout_seconds) && self.max_output_bytes > 0 && self.max_source_bytes > 0;
        if fine { Ok(()) } else { Err(Error::invalid("A limit for pictures is out of range: sides up to 8192, quality 1 to 100, 1 to 16 at once, 1 to 30 seconds.")) }
    }
}

pub const USUAL_SIZE: i64 = 50 << 20;
pub const MOST_SIZE: i64 = 5 << 30;
/// Another server of the project may have changed them.
const FRESH: Duration = Duration::from_secs(10);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Action { Read, Write, Delete, List, Update }
pub struct Bucket {
    pub name: String, pub public: bool, pub policies: [Option<Value>; 5], conds: [Option<Cond>; 5],
    pub max_size: Option<i64>, pub types: Vec<String>, pub cache_seconds: i32, pub description: String, pub pictures: Pictures, pub created_at: DateTime<Utc>, pub updated_at: DateTime<Utc>,
}
/// What a policy sees as `$record`.
pub struct Record;
impl Fields for Record {
    fn type_of(&self, field: &str) -> Option<&str> {
        Some(match field { "name" | "bucket" | "folder" | "owner_id" | "content_type" => "text", "size" => "bigint", "created_at" => "timestamp with time zone", "metadata" => "jsonb", _ => return None })
    }
}
pub const COLUMNS: &str = r#"name, public, "read", "write", "delete", list, max_size, types, cache_seconds, description, created_at, updated_at, "update", pictures"#;

impl Bucket {
    pub fn from(row: &Row) -> Self {
        let name: String = row.get(0);
        let policies: [Option<Value>; 5] = [row.get(2), row.get(3), row.get(4), row.get(5), row.get(12)];
        // one that cannot be read allows nothing
        let conds = policies.each_ref().map(|p| p.as_ref().map(|p| Cond::read(p).unwrap_or_else(|error| { tracing::error!(bucket = name, %error, "a bucket's policy cannot be read"); Cond::Const(false) })));
        Self { name, public: row.get(1), policies, conds, max_size: row.get(6), types: row.get(7), cache_seconds: row.get(8), description: row.get(9), pictures: serde_json::from_value(row.get(13)).unwrap_or_default(), created_at: row.get(10), updated_at: row.get(11) }
    }
    pub fn most(&self) -> i64 { self.max_size.unwrap_or(USUAL_SIZE).min(MOST_SIZE) }
    /// Whether it takes files of a type: all, or those it names (`image/png`, `image/*`).
    pub fn takes(&self, content_type: &str) -> bool {
        let plain = content_type.split(';').next().unwrap_or_default().trim().to_ascii_lowercase();
        self.types.is_empty() || self.types.iter().any(|t| t == "*/*" || *t == plain || t.strip_suffix('*').is_some_and(|start| start.ends_with('/') && plain.starts_with(start)))
    }
    pub fn cond(&self, action: Action) -> Option<&Cond> {
        let own = self.conds[action as usize].as_ref();
        match action { Action::Delete | Action::Update => own.or(self.conds[Action::Write as usize].as_ref()), Action::List => own.or(self.conds[Action::Read as usize].as_ref()), _ => own }
    }
    pub fn manage(&self) -> Value {
        let [read, write, delete, list, update] = &self.policies;
        json!({"name": self.name, "public": self.public, "policies": {"read": read, "write": write, "delete": delete, "list": list, "update": update}, "pictures": self.pictures, "max_size": self.max_size, "types": self.types,
            "cache_seconds": self.cache_seconds, "description": self.description, "created_at": self.created_at, "updated_at": self.updated_at})
    }
    /// What the client's `listBuckets` shows.
    pub fn shown(&self) -> Value { json!({"name": self.name, "public": self.public, "accepts": self.types, "max_bytes": self.most()}) }
}

/// Decides for one caller, with one idea of now.
pub struct Judge { about: Value, service: bool, signed_in: bool, policies: Arc<kernel::catalog::Catalog> }
impl Judge {
    pub fn new(app: &App, ctx: &Ctx) -> Self { Self { about: ctx.policy_context(), service: ctx.is_service(), signed_in: ctx.caller.is_some(), policies: app.catalog() } }
    pub fn service(&self) -> bool { self.service }
    pub fn sql(&self, bucket: &Bucket, action: Action, alias: &str, params: &mut Params) -> Where {
        if self.service || action == Action::Read && bucket.public { return Where::All; }
        let Some(cond) = bucket.cond(action) else { return Where::None };
        cond.to_sql(&self.about, &self.policies.policies, &Record, alias, params).unwrap_or_else(|error| { tracing::warn!(bucket = bucket.name, %error, "a bucket's policy could not be decided"); Where::None })
    }
    /// Refuses what no file at all would allow. Saying so gives nothing away about which files there are.
    pub fn ever(&self, bucket: &Bucket, action: Action) -> Result<()> {
        if self.sql(bucket, action, "o", &mut Params::default()) != Where::None { return Ok(()); }
        Err(if self.signed_in { Error::forbidden("The bucket's policy does not allow this.") } else { Error::unauthorized("Sign in to do that.").code("not_signed_in") })
    }
    /// Whether the policy decides by any of these fields.
    pub fn looks_at(&self, bucket: &Bucket, action: Action, fields: &[&str]) -> bool { !self.service && bucket.cond(action).is_some_and(|c| c.fields(&self.policies.policies).map_or(true, |f| f.iter().any(|f| fields.contains(&f.as_str())))) }
    /// Writing a file: a new one goes by `write`, one in the place of another by `update`.
    pub fn may_write(&self, bucket: &Bucket, new: &Value, old: Option<&Value>) -> bool { match old { None => self.may(bucket, Action::Write, new), Some(old) => self.may(bucket, Action::Update, new) && self.may(bucket, Action::Update, old) } }
    pub fn ever_write(&self, bucket: &Bucket) -> Result<()> { self.ever(bucket, Action::Write).or_else(|refused| self.ever(bucket, Action::Update).map_err(|_| refused)) }
    pub fn writing_looks_at(&self, bucket: &Bucket, fields: &[&str]) -> bool { self.looks_at(bucket, Action::Write, fields) || self.looks_at(bucket, Action::Update, fields) }
    pub fn may(&self, bucket: &Bucket, action: Action, record: &Value) -> bool {
        if self.service || action == Action::Read && bucket.public { return true; }
        let Some(cond) = bucket.cond(action) else { return false };
        let mut about = self.about.clone();
        about["record"] = record.clone();
        cond.evaluate(&about, &self.policies.policies).unwrap_or_else(|error| { tracing::warn!(bucket = bucket.name, %error, "a bucket's policy could not be decided"); false })
    }
}

pub struct Buckets { at: Instant, all: HashMap<String, Arc<Bucket>> }
impl Buckets {
    pub async fn load(client: &impl GenericClient) -> Result<Self> {
        let rows = client.query(&format!("SELECT {COLUMNS} FROM files.buckets"), &[]).await?;
        Ok(Self { at: Instant::now(), all: rows.iter().map(|r| { let b = Bucket::from(r); (b.name.clone(), Arc::new(b)) }).collect() })
    }
    pub fn list(&self) -> Vec<Arc<Bucket>> { let mut all: Vec<_> = self.all.values().cloned().collect(); all.sort_by(|a, b| a.name.cmp(&b.name)); all }
}
impl Files {
    pub async fn buckets(&self) -> Result<Arc<Buckets>> {
        if self.buckets.load().at.elapsed() > FRESH { self.read_buckets().await?; }
        Ok(self.buckets.load_full())
    }
    pub async fn read_buckets(&self) -> Result<()> { self.buckets.store(Arc::new(Buckets::load(&self.app.db().await?).await?)); Ok(()) }
    pub async fn bucket(&self, name: &str) -> Result<Arc<Bucket>> { self.buckets().await?.all.get(name).cloned().ok_or_else(|| Error::not_found(format!("There is no bucket called \"{name}\"."))) }
}

const PARTS: [&str; 5] = ["read", "write", "delete", "list", "update"];
/// Reads a bucket's policies as they were sent, and refuses one that names what is not there, a circle, or a field files do not have.
pub fn check(policies: &[Option<Value>; 5], known: &Policies) -> Result<()> {
    for (part, policy) in PARTS.iter().zip(policies) {
        let Some(policy) = policy else { continue };
        for field in Cond::read(policy)?.fields(known)? {
            if Record.type_of(&field).is_none() { return Err(Error::invalid(format!("The policy for \"{part}\" looks at \"{field}\", which a file does not have: name, bucket, folder, owner_id, size, content_type, created_at and metadata.")).code("unknown_field")); }
        }
    }
    Ok(())
}
/// Writes down which policies a bucket uses, so that none of them is deleted.
pub async fn write_uses(client: &impl GenericClient, bucket: &str, policies: &[Option<Value>; 5]) -> Result<()> {
    let places = PARTS.map(|part| format!("files:{bucket}.{part}"));
    client.execute("DELETE FROM pb.policy_uses WHERE place = ANY($1)", &[&places.as_slice()]).await?;
    for (place, policy) in places.iter().zip(policies) {
        let Some(policy) = policy else { continue };
        for name in Cond::read(policy)?.policies() { client.execute("INSERT INTO pb.policy_uses (place, policy) VALUES ($1, $2) ON CONFLICT DO NOTHING", &[place, &name]).await?; }
    }
    Ok(())
}
