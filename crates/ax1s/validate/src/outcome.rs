//! What your own check may answer.

use ax1s_core::{Error, Kind};
use std::borrow::Cow;

const NOT_RIGHT: Cow<'static, str> = Cow::Borrowed("This is not right.");

/// The answer of a function given to [`Field::with`](crate::Field::with): `true` or `Ok(())` when
/// the value is right; `false`, or an `Err` with a text or an [`Error`], when it is not.
#[diagnostic::on_unimplemented(
    message = "a check cannot answer with `{Self}`",
    note = "answer with `bool`, `Result<(), &'static str>`, `Result<(), String>` or `ax1s_core::Result`"
)]
pub trait Outcome {
    /// What is wrong, if anything.
    fn wrong(self) -> Option<Cow<'static, str>>;
}

impl Outcome for bool {
    fn wrong(self) -> Option<Cow<'static, str>> {
        (!self).then_some(NOT_RIGHT)
    }
}

macro_rules! texts {
    ($($text:ty),*) => {
        $(impl Outcome for Result<(), $text> {
            fn wrong(self) -> Option<Cow<'static, str>> {
                self.err().map(Into::into)
            }
        })*
    };
}
texts!(&'static str, String, Cow<'static, str>);

/// The message of an internal error is for logs, so it is not told to the person who asked.
impl Outcome for Result<(), Error> {
    fn wrong(self) -> Option<Cow<'static, str>> {
        self.err().map(|error| match error.kind() {
            Kind::Internal => "This could not be checked.".into(),
            _ => error.message().to_owned().into(),
        })
    }
}
