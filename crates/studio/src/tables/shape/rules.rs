//! What a field asks of its values, as Postgres can check it.

use kernel::Result;
use kernel::policy::ident;
use serde_json::{Value, json};

use crate::request::text;
use crate::tables::shape::types::{literal, stored, whole};

/// The condition of a field's `CHECK`: its list of values, its lengths, its pattern and its range, and what an email, an address or a list must look like.
/// `None` when the field asks for nothing.
pub fn rule(field: &Value) -> Option<String> {
    let (name, kind) = (
        ident(text(field, "name")),
        field["type"].as_str().unwrap_or("string"),
    );
    let mut all: Vec<String> = Vec::new();
    if let Some(list) = field["enum"]
        .as_array()
        .filter(|allowed| !allowed.is_empty())
    {
        all.push(format!(
            "{name} IN ({})",
            list.iter().map(literal).collect::<Vec<_>>().join(", ")
        ));
    }
    if ["string", "text", "email", "url"].contains(&kind) {
        if let Some(n) = whole(field, "min_length").filter(|n| *n > 0) {
            all.push(format!("char_length({name}) >= {n}"));
        }
        if let Some(n) = whole(field, "max_length").filter(|n| *n > 0 && kind != "string") {
            all.push(format!("char_length({name}) <= {n}"));
        }
        if let Some(p) = field["pattern"].as_str().filter(|p| !p.is_empty()) {
            all.push(format!("{name} ~ {}", literal(&json!(p))));
        }
    }
    if ["integer", "number"].contains(&kind) {
        for (key, sign) in [
            ("minimum", ">="),
            ("maximum", "<="),
            ("exclusive_minimum", ">"),
            ("exclusive_maximum", "<"),
        ] {
            if field[key].is_number() {
                all.push(format!("{name} {sign} {}", field[key]));
            }
        }
    }
    match kind {
        "email" => all.push(format!(r"{name} ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'")),
        "url" => all.push(format!("{name} ~ '^https?://[^[:space:]]+$'")),
        "array" => {
            all.push(format!("jsonb_typeof({name}) = 'array'"));
            if let Some(allowed) = field["items"]["enum"]
                .as_array()
                .filter(|allowed| !allowed.is_empty())
            {
                all.push(format!("{name} <@ {}::jsonb", literal(&json!(allowed))));
            }
        }
        "object" => all.push(format!("jsonb_typeof({name}) = 'object'")),
        _ => {}
    }
    (!all.is_empty()).then(|| all.join(" AND "))
}

/// What that constraint is called. One name for each column, so it can be found again without looking.
pub fn rule_name(column: &str) -> String {
    ident(&format!(
        "pb_rule_{}",
        column.chars().take(50).collect::<String>()
    ))
}
/// A field's default as SQL, with its type, so that Postgres never has to guess one.
pub fn default_sql(field: &Value) -> Result<Option<String>> {
    let ty = stored(field)?;
    Ok(field.get("default").filter(|v| !v.is_null()).map(|v| {
        if ty == "jsonb" {
            format!("{}::jsonb", literal(&json!(v.to_string())))
        } else {
            format!("{}::{ty}", literal(v))
        }
    }))
}
/// Whether a field must have a value.
pub fn required(field: &Value) -> bool {
    field["required"] == true && field["nullable"] != true
}
/// A whole column as `CREATE TABLE` and `ADD COLUMN` want it.
pub fn column_sql(field: &Value) -> Result<String> {
    let mut out = format!("{} {}", ident(text(field, "name")), stored(field)?);
    if let Some(default) = default_sql(field)? {
        out += &format!(" DEFAULT {default}");
    }
    if required(field) {
        out += " NOT NULL";
    }
    if field["unique"] == true {
        out += " UNIQUE";
    }
    if let Some(rule) = rule(field) {
        out += &format!(
            " CONSTRAINT {} CHECK ({rule})",
            rule_name(text(field, "name"))
        );
    }
    Ok(out)
}
