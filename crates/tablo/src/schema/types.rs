//! The types a field can have, and its default.
//!
//! Both end up in the text of a statement, so both are held to what is known: a type must match
//! a list, and a default is a quoted value or one of four functions.

use std::sync::LazyLock;

use kernel::{Error, Result};
use regex::Regex;
use serde_json::Value;

/// The types a field can have, as Postgres writes them.
static TYPE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(?:(?:text|citext|uuid|smallint|integer|bigint|numeric(?:\(\d{1,3}(?:, ?\d{1,2})?\))?|real|double precision|boolean|date|time|interval|timestamp with time zone|timestamp without time zone|jsonb|json|inet|bytea|character varying(?:\(\d{1,5}\))?)(?:\[\])?|vector\(\d{1,5}\))$").expect("it is written right")
});

/// The type as Postgres writes it.
pub fn type_of(text: &str) -> Result<String> {
    let text = text.trim().to_ascii_lowercase();
    let (base, list) = text
        .strip_suffix("[]")
        .map_or((text.as_str(), ""), |b| (b, "[]"));
    let base = match base {
        "string" => "text",
        "int" | "int4" => "integer",
        "int8" => "bigint",
        "int2" => "smallint",
        "float" | "float8" | "number" => "double precision",
        "float4" => "real",
        "bool" => "boolean",
        "decimal" => "numeric",
        "timestamptz" | "datetime" => "timestamp with time zone",
        "timestamp" => "timestamp without time zone",
        "varchar" => "character varying",
        other => other,
    };
    let full = format!(
        "{}{list}",
        base.replacen("varchar(", "character varying(", 1)
    );
    if TYPE.is_match(&full) {
        Ok(full)
    } else {
        Err(Error::invalid(format!(
            "There is no type called \"{text}\"."
        )))
    }
}

/// A default is a value, or one of the few functions that make one.
pub(crate) fn default_sql(ty: &str, value: &Value) -> Result<String> {
    let text = match value {
        Value::String(s) => s.trim().to_owned(),
        other => other.to_string(),
    };
    let made = text.to_ascii_lowercase();
    if matches!(
        made.as_str(),
        "now()" | "gen_random_uuid()" | "current_date" | "current_timestamp"
    ) {
        return Ok(made);
    }
    // as Studio shows it: 'draft'::text
    let plain = text
        .strip_prefix('\'')
        .and_then(|t| t.rsplit_once('\''))
        .filter(|(_, rest)| rest.is_empty() || rest.starts_with("::"))
        .map(|(v, _)| v.replace("''", "'"))
        .unwrap_or(text);
    if plain.contains('\0') {
        return Err(Error::invalid("That is not something a default can be."));
    }
    Ok(format!("'{}'::{ty}", plain.replace('\'', "''")))
}
