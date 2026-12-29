//! Who a request comes from: worked out once, before any handler, by [`identify`].
//!
//! Handlers ask for the result by its type:
//!
//! - [`Ctx`]: a request with one of the project's keys. The usual one.
//! - [`Admin`]: a secret key, or someone in Studio. For everything that manages the project.
//! - [`Open`]: no key needed. For webhooks from other services, links to files, and pages of
//!   sign-in. Such a handler has to check by itself who is asking.
//!
//! A handler that asks for none of these answers anyone, without knowing whom.

mod address;
mod caller_keys;
mod extract;
mod identify;

use std::{ops::Deref, sync::Arc};

use serde_json::{Value, json};

use crate::engine::{Caller, Credential, Error, Result, caller::policy_context};

pub use address::address;
pub use caller_keys::{
    CONNECTION_SECONDS, CallerKeys, MACHINE, PERSON, Resolve, caller_of, is_caller_key,
};
pub use identify::{Refused, identify};

/// A request with one of the project's keys (or from inside).
#[derive(Clone, Debug, Default)]
pub struct Ctx {
    pub credential: Credential,
    /// Who is signed in, if anyone.
    pub caller: Option<Caller>,
    pub ip: String,
    pub agent: Option<String>,
    /// The word a browser or an app sends to be known again: `x-device-id`, or the cookie
    /// `pb_device`.
    pub device: Option<String>,
    pub method: String,
    pub path: String,
    /// How many functions and events led here. Functions that set each other off are stopped when
    /// this gets too deep.
    pub depth: i32,
    /// The project's plain values, `$settings` in policies.
    pub values: Arc<Value>,
}

impl Ctx {
    /// Whether this goes past every policy: a secret key by itself. With someone's token beside
    /// it, the request is that person's and their policies apply.
    pub fn is_service(&self) -> bool {
        self.credential.is_service() && self.caller.is_none()
    }

    /// Who is signed in, or a 401.
    pub fn user(&self) -> Result<&Caller> {
        self.caller
            .as_ref()
            .ok_or_else(|| Error::unauthorized("Sign in first.").code("not_signed_in"))
    }

    /// Who asked, as a person reading a log knows them: an email address, or a key's id.
    pub fn actor(&self) -> Option<&str> {
        self.caller
            .as_ref()
            .map(|caller| caller.email.as_deref().unwrap_or(&caller.id))
            .or_else(|| self.credential.actor())
    }

    /// `$auth`, `$credential` and `$request` for policies.
    pub fn policy_context(&self) -> Value {
        let request = json!({"method": self.method, "path": self.path, "ip": self.ip});
        policy_context(self.caller.as_ref(), &self.credential, request, &self.values)
    }

    /// What a change to a table is written down with. The database function `pb.capture` puts it
    /// on the event.
    pub fn cause(&self) -> String {
        json!({"actor": self.actor(), "depth": self.depth}).to_string()
    }
}

/// A request that needs no key: webhooks from other services, links to files, sign-in with a
/// provider.
#[derive(Clone, Debug)]
pub struct Open(pub Ctx);

/// A secret key, or someone in Studio.
#[derive(Clone, Debug)]
pub struct Admin(pub Ctx);

impl Deref for Open {
    type Target = Ctx;

    fn deref(&self) -> &Ctx {
        &self.0
    }
}

impl Deref for Admin {
    type Target = Ctx;

    fn deref(&self) -> &Ctx {
        &self.0
    }
}
