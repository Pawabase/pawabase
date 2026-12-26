//! The SQL behind lists: files under a prefix, and the folders right below it.

use deadpool_postgres::GenericClient;
use kernel::{Result, policy::Params};

/// The most folders shown for one prefix.
const FOLDERS: usize = 1000;

/// The files of a bucket under a prefix, as SQL. Its names sort by their bytes, so the index
/// finds them.
pub fn under(bucket: &str, prefix: &str, params: &mut Params) -> String {
    let bucket = params.text(bucket);
    if prefix.is_empty() {
        return format!("o.bucket = {bucket}");
    }
    let (from, to) = (
        params.text(prefix),
        params.text(format!("{prefix}\u{10FFFF}")),
    );
    format!(
        "o.bucket = {bucket} AND o.name >= {from} AND o.name < {to} AND \
         starts_with(o.name, {from})"
    )
}

/// The folders right below a prefix. Each is found by skipping the one before, not by reading
/// what is in it.
pub async fn folders(
    client: &impl GenericClient,
    wanted: &str,
    prefix: &str,
    params: &Params,
) -> Result<Vec<String>> {
    let from = prefix.chars().count() + 1;
    let mut params = Params(params.0.clone());
    let start = params.text(prefix);
    let sql = format!(
        "WITH RECURSIVE f AS (
          (SELECT o.name, 1 AS n FROM files.objects o WHERE \
         {wanted} AND strpos(substr(o.name, {from}), '/') > 0 ORDER BY \
         o.name LIMIT 1)
          UNION ALL
          SELECT (SELECT o.name FROM files.objects o WHERE \
         {wanted} AND strpos(substr(o.name, {from}), '/') > 0 AND o.name \
         >= {start} || split_part(substr(f.name, {from}), '/', 1) || '0' \
         ORDER BY o.name LIMIT 1), f.n + 1
          FROM f WHERE f.name IS NOT NULL AND f.n < {FOLDERS}
        ) SELECT {start} || split_part(substr(name, {from}), \
         '/', 1) || '/' FROM f WHERE name IS NOT NULL"
    );
    Ok(client
        .query(&sql, &params.refs())
        .await?
        .iter()
        .map(|r| r.get(0))
        .collect())
}
