//! The tables as TypeScript, in the form the client library reads.

use kernel::{App, catalog::Column, policy::Kind};
use serde_json::json;

use crate::docs::{served, writable};

/// A type as TypeScript has it.
fn typescript_type(ty: &str) -> String {
    match Kind::of(ty) {
        Kind::Bool => "boolean".into(),
        Kind::Int | Kind::Number => "number".into(),
        Kind::Json => "Json".into(),
        Kind::List(_) => format!("{}[]", typescript_type(ty.trim_end_matches("[]"))),
        _ if ty.starts_with("vector") => "number[]".into(),
        _ => "string".into(),
    }
}

/// For each table three shapes: `Row` as it is read, `Insert` with what may be left out marked,
/// and `Update` with everything optional.
pub fn render(app: &App) -> String {
    let mut out = "export type Json = string | number | boolean | null | { [key: \
        string]: Json } | Json[];\n\nexport interface Database {\n"
        .to_owned();
    for t in served(app) {
        let name = |n: &str| {
            if n.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
                && !n.starts_with(|c: char| c.is_ascii_digit())
            {
                n.to_owned()
            } else {
                json!(n).to_string()
            }
        };
        let line = |c: &Column, may: bool| {
            format!(
                "      {}{}: {}{};\n",
                name(&c.name),
                if may { "?" } else { "" },
                typescript_type(&c.ty),
                if c.nullable { " | null" } else { "" }
            )
        };
        out += &format!("  {}: {{\n    Row: {{\n", name(&t.name));
        for c in t
            .columns
            .iter()
            .filter(|c| !t.settings.hidden.contains(&c.name))
        {
            out += &line(c, false);
        }
        out += "    };\n    Insert: {\n";
        for c in t.columns.iter().filter(|c| writable(&t, c)) {
            out += &line(c, c.nullable || c.default.is_some());
        }
        out += "    };\n    Update: {\n";
        for c in t
            .columns
            .iter()
            .filter(|c| writable(&t, c) && t.primary_key.as_ref() != Some(&c.name))
        {
            out += &line(c, true);
        }
        out += "    };\n  };\n";
    }
    out += "}\n";
    out
}
