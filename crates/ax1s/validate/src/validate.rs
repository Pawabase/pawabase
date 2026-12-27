//! The trait itself, for your types and for what holds them.

use crate::{Checker, Each};
use ax1s_core::Result;
use std::{
    collections::{BTreeMap, HashMap},
    rc::Rc,
    sync::Arc,
};

/// Something that can say whether it is right.
///
/// Mostly made with `#[derive(Validate)]`. By hand, only [`check`](Validate::check) is needed:
///
/// ```
/// use ax1s_validate::{Checker, Validate};
///
/// struct Range { from: u32, until: u32 }
///
/// impl Validate for Range {
///     fn check(&self, c: &mut Checker) {
///         if self.until < self.from {
///             c.field("until", &self.until).fail("Must not be before the start.");
///         }
///     }
/// }
/// assert!(Range { from: 2, until: 1 }.validate().is_err());
/// ```
#[diagnostic::on_unimplemented(
    message = "`{Self}` cannot be checked, because it is not `Validate`",
    note = "add `#[derive(Validate)]` to `{Self}`"
)]
pub trait Validate {
    /// Tells the checker about everything that is wrong.
    fn check(&self, c: &mut Checker);

    /// Nothing, or an error of kind `Invalid` with every message in its details:
    /// `{ "email": ["This is not an email address."] }`.
    fn validate(&self) -> Result {
        let mut checker = Checker::new();
        self.check(&mut checker);
        checker.finish()
    }
}

macro_rules! through {
    ($($holder:ty),*) => {
        $(impl<T: Validate + ?Sized> Validate for $holder {
            fn check(&self, c: &mut Checker) {
                (**self).check(c);
            }
        })*
    };
}
through!(&T, Box<T>, Rc<T>, Arc<T>);

impl<T: Validate> Validate for Option<T> {
    fn check(&self, c: &mut Checker) {
        if let Some(value) = self {
            value.check(c);
        }
    }
}

macro_rules! items {
    ($([$($params:tt)*] $holder:ty;)*) => {
        $(impl<$($params)*> Validate for $holder {
            fn check(&self, c: &mut Checker) {
                self.each(&mut |step, item| c.at(step, |c| item.check(c)));
            }
        })*
    };
}
items! {
    [T: Validate] [T];
    [T: Validate] Vec<T>;
    [T: Validate, const N: usize] [T; N];
    [K: std::fmt::Display, T: Validate, S] HashMap<K, T, S>;
    [K: std::fmt::Display, T: Validate] BTreeMap<K, T>;
}
