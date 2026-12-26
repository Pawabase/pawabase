//! One step of changing a table.

use serde_json::{Value, json};

/// One thing done to the database, and how to undo it.
#[derive(Clone)]
pub struct Change {
    /// What kind of step it is, such as `add_column`.
    pub op: &'static str,
    pub column: Option<String>,
    pub index: Option<String>,
    /// The step in words, for the history.
    pub detail: String,
    /// Nothing is lost by it. One that is not safe has to be confirmed.
    pub safe: bool,
    pub up: Vec<String>,
    pub down: Vec<String>,
    /// The table in the schema `parked` that has what the step removed.
    pub parked: Option<String>,
}
impl Change {
    /// A safe step. Whoever makes one that loses something says so afterwards.
    pub fn new(
        op: &'static str,
        column: Option<&str>,
        detail: String,
        up: Vec<String>,
        down: Vec<String>,
    ) -> Self {
        Self {
            op,
            column: column.map(Into::into),
            index: None,
            detail,
            safe: true,
            up,
            down,
            parked: None,
        }
    }
    /// What the step is known by on the page: its kind, and the index or column it is about.
    pub fn id(&self) -> String {
        format!(
            "{}:{}",
            self.op,
            self.index
                .as_deref()
                .or(self.column.as_deref())
                .unwrap_or_default()
        )
    }
    /// The step as the page shows it and as the history keeps it.
    pub fn view(&self) -> Value {
        json!({
            "id": self.id(),
            "op": self.op,
            "sql": self.up,
            "down": self.down,
            "safe": self.safe,
            "column": self.column,
            "index": self.index,
            "detail": self.detail
        })
    }
}
