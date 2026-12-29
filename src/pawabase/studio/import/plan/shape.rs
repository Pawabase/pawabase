//! The tables of the other database as its catalog has them.

use ax1s_db::{Db, sql};
use serde::Deserialize;

use super::super::rules::Policy;
use crate::engine::{Error, Result};

#[derive(Debug, Deserialize)]
pub struct Shape {
    pub oid: i64,
    pub schema: String,
    pub name: String,
    pub rows: i64,
    /// Row level security is on.
    pub guarded: bool,
    /// What `anon` and `authenticated` may do at all: letters of `raw`+`d`, as policies have them.
    pub anon: String,
    pub signed_in: String,
    pub columns: Vec<Column>,
    pub rules: Vec<Constraint>,
    pub indexes: Vec<Index>,
    pub policies: Vec<Policy>,
    pub parts: Vec<(i64, String)>,
}

#[derive(Debug, Deserialize)]
pub struct Column {
    pub name: String,
    /// As Postgres writes it, with the schema when it is not one of its own.
    pub ty: String,
    pub required: bool,
    pub usual: Option<String>,
    /// It counts by itself.
    pub identity: bool,
    /// Worked out from others.
    pub generated: bool,
    /// Its type, or the type in its list, when that is not one of Postgres.
    pub own: Option<Own>,
}

/// A type somebody made.
#[derive(Debug, Deserialize)]
pub struct Own {
    pub name: String,
    /// `schema.name`, quoted as in `ty`.
    pub written: String,
    /// `e` for a list of words, `d` for another type with rules, `c` for several fields in one.
    pub kind: String,
    /// The extension it comes from.
    pub extension: Option<String>,
    pub words: Vec<String>,
    pub base: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct Constraint {
    pub name: String,
    /// `p`, `u`, `c`, `x` or `f`.
    pub kind: String,
    pub text: String,
    pub columns: Vec<String>,
    /// For `f`: the table, its schema, its columns, and what happens on a change there.
    pub to: Option<i64>,
    pub to_name: Option<String>,
    pub to_columns: Vec<String>,
    pub on_delete: String,
    pub on_update: String,
}

#[derive(Debug, Deserialize)]
pub struct Index {
    pub name: String,
    pub unique: bool,
    pub text: String,
}

/// Every table of these schemas, each as one piece of JSON.
pub async fn read(db: &Db, schemas: &[String]) -> Result<Vec<Shape>> {
    let found: Vec<serde_json::Value> = db
        .values(sql!(
            "SELECT json_build_object(
                'oid', c.oid::bigint, 'schema', n.nspname, 'name', c.relname,
                'rows', (SELECT coalesce(sum(greatest(p.reltuples, 0)), 0)::bigint FROM pg_class p
                    WHERE p.oid IN (SELECT relid FROM pg_partition_tree(c.oid) WHERE isleaf) OR p.oid = c.oid),
                'guarded', c.relrowsecurity,
                'anon', (SELECT coalesce(string_agg(l, ''), '') FROM (VALUES ('r', 'SELECT'), ('a', 'INSERT'), ('w', 'UPDATE'), ('d', 'DELETE')) v(l, p)
                    JOIN pg_roles g ON g.rolname = 'anon' WHERE has_table_privilege(g.oid, c.oid, p)),
                'signed_in', (SELECT coalesce(string_agg(l, ''), '') FROM (VALUES ('r', 'SELECT'), ('a', 'INSERT'), ('w', 'UPDATE'), ('d', 'DELETE')) v(l, p)
                    JOIN pg_roles g ON g.rolname = 'authenticated' WHERE has_table_privilege(g.oid, c.oid, p)),
                'columns', (SELECT coalesce(json_agg(json_build_object(
                        'name', a.attname, 'ty', format_type(a.atttypid, a.atttypmod), 'required', a.attnotnull,
                        'usual', pg_get_expr(d.adbin, d.adrelid), 'identity', a.attidentity <> '',
                        'generated', a.attgenerated <> '',
                        'own', CASE WHEN tn.nspname <> 'pg_catalog' THEN json_build_object(
                            'name', t.typname, 'written', format_type(t.oid, NULL),
                            'kind', t.typtype,
                            'extension', (SELECT e.extname FROM pg_depend x JOIN pg_extension e ON e.oid = x.refobjid
                                WHERE x.classid = 'pg_type'::regclass AND x.objid = t.oid AND x.deptype = 'e' LIMIT 1),
                            'words', (SELECT coalesce(json_agg(e.enumlabel ORDER BY e.enumsortorder), '[]') FROM pg_enum e WHERE e.enumtypid = t.oid),
                            'base', CASE WHEN t.typtype = 'd' THEN format_type(t.typbasetype, t.typtypmod) END) END
                    ) ORDER BY a.attnum), '[]')
                    FROM pg_attribute a JOIN pg_type o ON o.oid = a.atttypid
                    JOIN pg_type t ON t.oid = CASE WHEN o.typelem <> 0 AND o.typlen = -1 AND o.typcategory = 'A' THEN o.typelem ELSE o.oid END
                    JOIN pg_namespace tn ON tn.oid = t.typnamespace
                    LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                    WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped),
                'rules', (SELECT coalesce(json_agg(json_build_object(
                        'name', r.conname, 'kind', r.contype, 'text', pg_get_constraintdef(r.oid),
                        'columns', ARRAY(SELECT a.attname FROM unnest(r.conkey) WITH ORDINALITY k(n, i)
                            JOIN pg_attribute a ON a.attrelid = r.conrelid AND a.attnum = k.n ORDER BY i),
                        'to', nullif(r.confrelid, 0)::bigint, 'to_name', nullif(r.confrelid, 0)::regclass::text,
                        'to_columns', ARRAY(SELECT a.attname FROM unnest(r.confkey) WITH ORDINALITY k(n, i)
                            JOIN pg_attribute a ON a.attrelid = r.confrelid AND a.attnum = k.n ORDER BY i),
                        'on_delete', r.confdeltype, 'on_update', r.confupdtype) ORDER BY r.contype, r.conname), '[]')
                    FROM pg_constraint r WHERE r.conrelid = c.oid AND r.contype IN ('p', 'u', 'c', 'x', 'f')),
                'indexes', (SELECT coalesce(json_agg(json_build_object(
                        'name', ic.relname, 'unique', i.indisunique, 'text', pg_get_indexdef(i.indexrelid)) ORDER BY ic.relname), '[]')
                    FROM pg_index i JOIN pg_class ic ON ic.oid = i.indexrelid
                    WHERE i.indrelid = c.oid AND i.indisvalid AND NOT EXISTS (SELECT 1 FROM pg_constraint r
                        WHERE r.conindid = i.indexrelid AND r.contype IN ('p', 'u', 'x'))),
                'policies', (SELECT coalesce(json_agg(json_build_object(
                        'name', p.polname, 'command', p.polcmd, 'permissive', p.polpermissive,
                        'roles', ARRAY(SELECT CASE WHEN o = 0 THEN 'public' ELSE pg_get_userbyid(o)::text END FROM unnest(p.polroles) o),
                        'using', pg_get_expr(p.polqual, p.polrelid), 'check', pg_get_expr(p.polwithcheck, p.polrelid)) ORDER BY p.polname), '[]')
                    FROM pg_policy p WHERE p.polrelid = c.oid),
                'parts', CASE WHEN c.relkind = 'p'
                    THEN (SELECT coalesce(json_agg(json_build_array(relid::oid::bigint, relid::regclass::text) ORDER BY relid::regclass::text), '[]')
                        FROM pg_partition_tree(c.oid) WHERE isleaf)
                    ELSE json_build_array(json_build_array(c.oid::bigint, c.oid::regclass::text)) END)
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition AND n.nspname = ANY({schemas})
                AND NOT EXISTS (SELECT 1 FROM pg_depend x WHERE x.classid = 'pg_class'::regclass AND x.objid = c.oid AND x.deptype = 'e')
            ORDER BY n.nspname, c.relname"
        ))
        .await?;
    found.into_iter().map(|one| serde_json::from_value(one).map_err(Error::internal)).collect()
}

/// The policies on files.
pub async fn file_policies(db: &Db) -> Result<Vec<Policy>> {
    let found: Vec<serde_json::Value> = db
        .values(sql!(
            "SELECT json_build_object('name', p.polname, 'command', p.polcmd, 'permissive', p.polpermissive,
                'roles', ARRAY(SELECT CASE WHEN o = 0 THEN 'public' ELSE pg_get_userbyid(o)::text END FROM unnest(p.polroles) o),
                'using', pg_get_expr(p.polqual, p.polrelid), 'check', pg_get_expr(p.polwithcheck, p.polrelid))
            FROM pg_policy p WHERE p.polrelid = to_regclass('storage.objects') ORDER BY p.polname"
        ))
        .await?;
    found.into_iter().map(|one| serde_json::from_value(one).map_err(Error::internal)).collect()
}
