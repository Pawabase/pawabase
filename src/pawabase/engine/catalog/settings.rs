//! What a project sets about a table: who may do what with it, and what the API does with it
//! besides. Written in Studio and stored in `pb.tables`.

use std::collections::{BTreeMap, HashMap};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::engine::policy::{Cond, PolicyError};

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct TableSettings {
    pub operations: BTreeMap<Operation, Rule>,
    /// Filled with the caller's id when a row is made, and never taken from what they send.
    pub owner_field: Option<String>,
    /// Whether changes become events, for realtime, functions and webhooks.
    pub events: bool,
    /// The fields `?q=` looks in.
    pub search: Vec<String>,
    /// Fields only a secret key sees.
    pub hidden: Vec<String>,
    /// Fields only a secret key may write.
    pub readonly: Vec<String>,
}

impl TableSettings {
    /// Reads the policies, or says what is wrong with one.
    pub fn rules(&self) -> Result<Rules, PolicyError> {
        let mut rules = HashMap::new();
        for (operation, rule) in &self.operations {
            match rule {
                Rule::Off(false) => {}
                // Someone who writes `true` may mean "anyone". That has to be said: `"public"`.
                Rule::Off(true) => {
                    return Err(PolicyError("an operation is false, or a policy".into()));
                }
                Rule::Policy(policy) => {
                    rules.insert(*operation, Cond::read(policy)?);
                }
            }
        }
        Ok(Rules(rules))
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Operation {
    List,
    Get,
    Create,
    Update,
    Delete,
}

impl Operation {
    pub const ALL: [Self; 5] = [Self::List, Self::Get, Self::Create, Self::Update, Self::Delete];
}

/// `false` turns an operation off; a policy is a name or a condition.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(untagged)]
pub enum Rule {
    Off(bool),
    Policy(Value),
}

/// The settings' policies, read. What is not there is not allowed without a secret key.
#[derive(Clone, Debug, Default)]
pub struct Rules(HashMap<Operation, Cond>);

impl Rules {
    pub fn of(&self, operation: Operation) -> Option<&Cond> {
        self.0.get(&operation)
    }

    /// Closes every operation whose policy `check` finds something wrong with, and gives what it
    /// said.
    pub(super) fn close(
        &mut self,
        check: impl Fn(&Cond) -> Result<(), PolicyError>,
    ) -> Vec<(Operation, PolicyError)> {
        let mut closed = Vec::new();
        for operation in Operation::ALL {
            if let Some(Err(error)) = self.0.get(&operation).map(&check) {
                self.0.insert(operation, Cond::Const(false));
                closed.push((operation, error));
            }
        }
        closed
    }
}
