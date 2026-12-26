//! Looking for words in the fields a table names for it.

use kernel::{catalog::Table, policy::ident};

/// The words looked in, as one text. The search index is made on exactly this.
pub fn search_vector(table: &Table, alias: &str) -> Option<String> {
    let prefix = if alias.is_empty() {
        String::new()
    } else {
        format!("{alias}.")
    };
    let fields: Vec<String> = table
        .settings
        .search
        .iter()
        .filter(|f| table.column(f).is_some())
        .map(|f| format!("coalesce({prefix}{}, '')", ident(f)))
        .collect();
    (!fields.is_empty()).then(|| format!("to_tsvector('simple', {})", fields.join(" || ' ' || ")))
}

/// What someone typed as a search for all of its words, the last of which may be half written.
pub fn search_words(text: &str) -> Option<String> {
    let words: Vec<String> = text
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .take(12)
        .map(|w| format!("{}:*", w.to_lowercase()))
        .collect();
    (!words.is_empty()).then(|| words.join(" & "))
}
