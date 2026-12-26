//! Reading a table's description: what the catalog knows of it, with what Studio wrote beside that.

use kernel::Result;
use kernel::catalog::Table;
use serde_json::Value;

use crate::client::Studio;
use crate::tables::{missing, shape};

impl Studio {
    /// The table as the database has it now.
    pub fn table(&self, name: &str) -> Result<Table> {
        self.app
            .catalog()
            .tables
            .get(name)
            .cloned()
            .ok_or_else(|| missing(name))
    }
    /// One table as Studio describes it. A table that is not served is not one of Studio's: see `outside`.
    pub async fn definition(&self, name: &str) -> Result<Value> {
        let t = self.table(name)?;
        if !t.exposed {
            return Err(missing(name));
        }
        Ok(shape::define(
            &t,
            self.kept_one("table", name).await?.as_ref(),
        ))
    }
    /// Every table that is served, by name.
    pub async fn definitions(&self) -> Result<Vec<Value>> {
        let (kept, catalog) = (self.kept("table").await?, self.app.catalog());
        let mut all: Vec<&Table> = catalog.tables.values().filter(|t| t.exposed).collect();
        all.sort_by(|a, b| a.name.cmp(&b.name));
        Ok(all
            .into_iter()
            .map(|t| shape::define(t, kept.iter().find(|k| k["name"] == t.name.as_str())))
            .collect())
    }
}
