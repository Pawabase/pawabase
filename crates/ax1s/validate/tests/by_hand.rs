//! The same without the macro, and what must not go wrong whoever sends it.

use ax1s_core::Error;
use ax1s_validate::{Checker, Text, Validate};

struct Secret(String);

impl Text for Secret {
    fn text(&self) -> Option<&str> {
        Some(&self.0)
    }
}

#[test]
fn an_answer_does_not_grow_with_what_was_sent() {
    let list = vec![String::new(); 100_000];
    let mut c = Checker::new();
    c.field("list", &list).each(|item| {
        item.not_blank().email();
    });
    let error = c.finish().unwrap_err();
    assert_eq!(error.details_ref().unwrap().as_object().unwrap().len(), 50);
}

#[test]
fn internal_errors_do_not_leak() {
    let mut c = Checker::new();
    c.field("name", "x")
        .with(|_: &str| Err(Error::internal("password=hunter2")));
    let error = c.finish().unwrap_err();
    assert_eq!(
        error.details_ref().unwrap()["name"][0],
        "This could not be checked."
    );
}

#[test]
fn numbers_keep_their_own_type() {
    let mut c = Checker::new();
    // As f64 these two would be the same number.
    c.field("big", &9_007_199_254_740_993_u64)
        .range(..=9_007_199_254_740_992);
    c.field("nan", &f64::NAN).range(0.0..1.0);
    c.field("none", &None::<i32>).range(5..);
    let error = c.finish().unwrap_err();
    let details = error.details_ref().unwrap();
    assert_eq!(details["big"][0], "Must be at most 9007199254740992.");
    assert_eq!(details["nan"][0], "Must be at least 0 and less than 1.");
    assert!(details.get("none").is_none());
}

#[test]
fn your_own_text_types_have_all_checks() {
    struct Login(Secret);
    impl Validate for Login {
        fn check(&self, c: &mut Checker) {
            c.field("password", &self.0).not_blank().contains("!");
        }
    }
    assert!(Login(Secret("a!".into())).validate().is_ok());
    assert!(vec![Login(Secret("a".into()))].validate().is_err());
}
