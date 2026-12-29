//! What someone who signs up is asked: details about them, and to accept the project's terms.
//!
//! An admin chooses the questions. The API holds everyone to them, so an app that forgets one is
//! told.

mod answers;
mod fields;
mod form;
mod terms;

pub use form::{Form, phone};
pub use terms::Terms;
