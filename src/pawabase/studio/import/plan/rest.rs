//! What is in a project besides its tables: files, people, and what stays behind.

use ax1s_db::{Db, Record, sql};
use serde_json::{Value, json};

use super::{Bucket, Finding, Plan, shape::file_policies};
use crate::engine::Result;
use crate::studio::import::{
    rules::{Found, Place, rule},
    source::Keys,
};

pub async fn there(db: &Db, table: &str) -> Result<bool> {
    Ok(db.value(sql!("SELECT to_regclass({table}) IS NOT NULL")).await?)
}

/// A bucket's name as names are here.
fn name(given: &str, taken: &[Bucket]) -> String {
    let fits = |c: char| c.is_ascii_lowercase() || c.is_ascii_digit() || "-_".contains(c);
    let clean: String =
        given.to_lowercase().chars().map(|c| if fits(c) { c } else { '-' }).take(55).collect();
    let mut name = clean.trim_matches(['-', '_']).to_owned();
    if name.len() < 2 {
        name = format!("bucket-{name}").trim_end_matches('-').into();
    }
    let (first, mut n) = (name.clone(), 2);
    while taken.iter().any(|bucket| bucket.name == name) {
        name = format!("{first}-{n}");
        n += 1;
    }
    name
}

pub async fn files(db: &Db, plan: &mut Plan, found: &mut Found) -> Result<()> {
    if !there(db, "storage.buckets").await? || !there(db, "storage.objects").await? {
        return Ok(());
    }
    let policies = file_policies(db).await?;
    let buckets: Vec<Value> = db
        .values(sql!(
            "SELECT jsonb_build_object('id', b.id, 'public', coalesce(b.public, false),
                'max', to_jsonb(b) -> 'file_size_limit', 'types', to_jsonb(b) -> 'allowed_mime_types',
                'files', count(o.id), 'bytes', coalesce(sum((o.metadata ->> 'size')::bigint), 0))
            FROM storage.buckets b LEFT JOIN storage.objects o ON o.bucket_id = b.id
            GROUP BY b.id ORDER BY b.id"
        ))
        .await?;
    for one in buckets {
        let source = one["id"].as_str().unwrap_or_default().to_owned();
        let public = one["public"] == true;
        let (mut said, mut locked) = (json!({}), 0);
        for (action, letter) in
            [("read", "r"), ("list", "r"), ("write", "a"), ("update", "w"), ("delete", "d")]
        {
            let rule = rule(&policies, letter, Place { bucket: Some(&source) }, found);
            // a public bucket's files can be read by whoever knows their address
            let open = rule.policy == true || (action == "read" && public);
            said[action] = if open { json!("public") } else { rule.policy };
            if !rule.problems.is_empty() && !open {
                locked += 1;
                plan.findings.push(Finding {
                    level: "review".into(),
                    area: "files".into(),
                    subject: format!("bucket {source} ({action})"),
                    message: format!("stricter than it was: {}", rule.problems.join("; ")),
                    source: Some(rule.source),
                });
            }
        }
        let name = name(&source, &plan.buckets);
        if name != source {
            plan.note("info", "files", &format!("bucket {source}"), format!("called {name} here"));
        }
        let mut settings = json!({"name": name, "public": public, "policies": said});
        if one["max"].as_i64().is_some_and(|max| max > 0) {
            settings["max_size"] = json!(one["max"].as_i64().unwrap_or(0).min(5 << 30));
        }
        if one["types"].as_array().is_some_and(|types| !types.is_empty()) {
            settings["types"] = one["types"].clone();
        }
        plan.buckets.push(Bucket {
            source,
            name,
            public,
            files: one["files"].as_i64().unwrap_or(0),
            bytes: one["bytes"].as_i64().unwrap_or(0),
            settings,
            locked,
        });
    }
    Ok(())
}

pub async fn people(db: &Db, plan: &mut Plan) -> Result<()> {
    if !there(db, "auth.users").await? {
        return Ok(());
    }
    let row: Record = db
        .one(sql!(
            "SELECT count(*) FILTER (WHERE NOT guest), count(*) FILTER (WHERE guest) FROM (
                SELECT coalesce((to_jsonb(u) ->> 'is_anonymous')::boolean, false) AS guest
                FROM auth.users u WHERE to_jsonb(u) ->> 'deleted_at' IS NULL) x"
        ))
        .await?;
    plan.users = row.get(0);
    let guests: i64 = row.get(1);
    if guests > 0 {
        let message = format!("{guests} are not moved: they have nothing to sign in with again");
        plan.note("info", "people", "guests", message);
    }
    Ok(())
}

/// Says once what does not come along.
pub async fn left(db: &Db, keys: &Keys, plan: &mut Plan) -> Result<()> {
    let schemas = &keys.schemas;
    let found: Vec<Record> = db
        .all(sql!(
            "SELECT 'view', n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE c.relkind IN ('v', 'm') AND n.nspname = ANY({schemas})
                AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')
            UNION ALL SELECT 'function', n.nspname || '.' || p.proname || '()' FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = ANY({schemas}) AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')
            UNION ALL SELECT 'trigger', n.nspname || '.' || c.relname || ': ' || t.tgname FROM pg_trigger t
                JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE NOT t.tgisinternal AND n.nspname = ANY({schemas})
            ORDER BY 1, 2 LIMIT 500"
        ))
        .await?;
    for row in &found {
        let (kind, name): (String, String) = (row.get(0), row.get(1));
        let message = match kind.as_str() {
            "view" => "a view is not moved: make it again in the SQL editor, or as a function",
            "function" => "a database function is not moved: write it again as a function",
            _ => "a trigger is not moved: run a function on the table's events instead",
        };
        plan.note("manual", "code", &name, message);
    }
    plan.note(
        "manual",
        "code",
        "Edge Functions",
        "they are not in the database: deploy each again",
    );
    if keys.access_token.is_empty() {
        let message = "without an access token they are not read: set them under Sign-in";
        plan.note("manual", "sign-in", "sign-in settings", message);
    }
    if !plan.buckets.is_empty() && !keys.has_files() {
        let message =
            "without the project URL and the service role key, buckets are made but stay empty";
        plan.note("manual", "files", "files", message);
    }
    Ok(())
}
