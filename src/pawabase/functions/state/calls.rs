//! The calls that run now.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};

use crate::engine::Caller;

use crate::functions::state::lock;

/// One running call, and what it may do. Its word stops working when it is over.
pub struct Call {
    pub function: String,
    pub caller: Option<Caller>,
    pub admin: bool,
    pub sql: bool,
    pub depth: i32,
    pub ip: String,
    pub agent: Option<String>,
}
impl Call {
    /// Who the audit log and the history say did it: the caller, or the function itself.
    pub fn actor(&self) -> String {
        self.caller.as_ref().map_or_else(
            || format!("function:{}", self.function),
            |c| c.email.clone().unwrap_or_else(|| c.id.clone()),
        )
    }
}

/// A call that is open. Dropping it ends what its word opens.
pub struct OpenCall<'a> {
    pub calls: &'a Mutex<HashMap<String, Arc<Call>>>,
    pub word: String,
}
impl Drop for OpenCall<'_> {
    fn drop(&mut self) {
        lock(self.calls).remove(&self.word);
    }
}
