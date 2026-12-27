//! Sessions: the tokens someone gets, how they get new ones, and how it ends.

mod refresh;
mod sign_in;
mod store;

pub use sign_in::Proof;
pub use store::{Ended, end, end_all, list};
