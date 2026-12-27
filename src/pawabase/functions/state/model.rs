//! What a function is, and what waits for events.

use std::time::Duration;

use serde::{Deserialize, Serialize};

/// Who may call a function.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum Access {
    Named(Named),
    Roles(Vec<String>),
}
/// Everyone, whoever has a key, or whoever is signed in.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Named {
    Public,
    Key,
    SignedIn,
}
/// A function as it runs now.
#[derive(Debug)]
pub struct Function {
    pub name: String,
    pub access: Access,
    pub admin: bool,
    pub sql: bool,
    pub timeout: Duration,
    pub version: i32,
    pub code: String,
}
/// What waits for events, looked at for every one of them.
#[derive(Debug, Default)]
pub struct Listening {
    pub triggers: Vec<(String, String)>,
    pub endpoints: Vec<(String, Vec<String>)>,
}
