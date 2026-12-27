//! Channels: who may do what on one, and the messages that travel on it.
//!
//! - [`names`]: which names channels, events and patterns can have.
//! - [`pattern`]: matching a channel's name against a pattern.
//! - [`rule`]: one rule, with its policies.
//! - [`rule_set`]: all rules, and which one holds for a channel.
//! - [`defaults`]: Studio's settings, for channels without a rule of their own.
//! - [`policy_uses`]: which policies rules use, so that none of them is deleted.
//! - [`authorize`]: whether someone may do something on a channel.
//! - [`message`], [`publish`], [`history`]: a message, sending it, and reading it later.

pub mod authorize;
pub mod defaults;
pub mod history;
pub mod message;
pub mod names;
pub mod pattern;
pub mod policy_uses;
pub mod publish;
pub mod rule;
pub mod rule_set;
