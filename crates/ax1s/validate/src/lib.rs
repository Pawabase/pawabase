//! Checks input and says everything that is wrong at once.
//!
//! ```
//! # #[cfg(feature = "derive")] {
//! use ax1s_validate::Validate;
//!
//! #[derive(Validate)]
//! struct NewUser {
//!     #[check(len(2..=50))]
//!     name: String,
//!     #[check(email)]
//!     email: String,
//!     #[check(url)] // checked only when it is there
//!     website: Option<String>,
//! }
//!
//! let user = NewUser { name: "Ada".into(), email: "ada".into(), website: None };
//! let error = user.validate().unwrap_err();
//! assert_eq!(error.status(), 400);
//! assert_eq!(error.details_ref().unwrap()["email"][0], "This is not an email address.");
//! # }
//! ```
//!
//! Each check in `#[check(...)]` is a method of [`Field`], where all of them are described.
//! The same without the macro:
//!
//! ```
//! use ax1s_validate::{Checker, Validate};
//!
//! struct Login { email: String, password: String }
//!
//! impl Validate for Login {
//!     fn check(&self, c: &mut Checker) {
//!         c.field("email", &self.email).email();
//!         c.field("password", &self.password).message("Too short.").len(12..);
//!     }
//! }
//!
//! assert!(Login { email: "a@b.io".into(), password: "secret".into() }.validate().is_err());
//! ```

mod checker;
mod field;
mod formats;
mod kinds;
mod outcome;
mod ranges;
mod validate;

pub use checker::{Checker, Step};
pub use field::Field;
pub use kinds::{Each, Length, Present, Text, Value};
pub use outcome::Outcome;
pub use ranges::Lengths;
pub use validate::Validate;

/// Writes [`Validate`] for a struct or an enum, from `#[check(...)]` on its fields.
///
/// - `#[check(len(2..=50), email)]` calls these methods of [`Field`], in this order.
/// - `message = "..."` replaces the text of the checks in the same `#[check(...)]`. Write a second
///   `#[check(...)]` on the field for checks with another text.
/// - `matches(other)` takes the name of another field; `each(...)` takes checks for every item;
///   `pattern("...")` takes a regular expression, which is checked while your code compiles.
/// - `#[check(with(function))]` above the struct gets the whole struct.
///
/// Names in errors are those `serde` reads: `rename`, `rename_all`, `flatten` and the tags of enums
/// are followed. The field of a struct such as `struct Email(String)` has no name of its own.
///
/// ```
/// use ax1s_validate::Validate;
///
/// #[derive(Validate)]
/// #[check(with(in_order))]
/// struct Booking {
///     from: u32,
///     until: u32,
///     #[check(len(1..=3), each(trimmed, len(1..=40)))]
///     guests: Vec<String>,
///     #[check(one_of("card", "cash"), message = "Pay by card or in cash.")]
///     payment: String,
/// }
///
/// fn in_order(booking: &Booking) -> Result<(), &'static str> {
///     if booking.from < booking.until { Ok(()) } else { Err("It ends before it starts.") }
/// }
/// ```
#[cfg(feature = "derive")]
pub use ax1s_validate_macros::Validate;

/// For ax1s-http only.
#[doc(hidden)]
#[cfg(feature = "derive")]
pub use ax1s_validate_macros::__validate_in_http;

/// The code in the README must work too.
#[cfg(all(doctest, feature = "derive", feature = "regex"))]
#[doc = include_str!("../README.md")]
struct Readme;

/// For the macro only.
#[doc(hidden)]
#[cfg(feature = "regex")]
pub mod __private {
    pub use regex::Regex;
    pub use std::sync::LazyLock;

    /// The macro made this expression itself, and tried it while compiling.
    pub fn regex(pattern: &str) -> Regex {
        Regex::new(pattern).unwrap_or_else(|error| panic!("{error}"))
    }
}
