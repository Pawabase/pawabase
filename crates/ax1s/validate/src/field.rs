//! The checks. Each one is a method, and `#[check(...)]` only calls them.

use crate::{
    Checker, Each, Length, Lengths, Outcome, Present, Step, Text, Validate, Value, formats,
    ranges::{say_length, say_range},
};
use std::{borrow::Cow, fmt::Display, net::IpAddr, ops::RangeBounds};

/// One value being checked, with every check there is.
///
/// A value that is `None` passes all of them except [`required`](Field::required).
///
/// ```
/// use ax1s_validate::Checker;
///
/// let mut c = Checker::new();
/// c.field("name", "Ada ").len(2..=50).trimmed();
/// c.field("age", &17_u8).message("You are too young.").range(18..);
/// assert_eq!(
///     c.finish().unwrap_err().details_ref().unwrap().to_string(),
///     r#"{"age":["You are too young."],"name":["Must not start or end with a space."]}"#,
/// );
/// ```
pub struct Field<'a, T: ?Sized> {
    checker: &'a mut Checker,
    value: &'a T,
    message: Option<Cow<'static, str>>,
    named: bool,
}

impl<T: ?Sized> Drop for Field<'_, T> {
    fn drop(&mut self) {
        if self.named {
            self.checker.leave();
        }
    }
}

impl<'a, T: ?Sized> Field<'a, T> {
    pub(crate) fn new(checker: &'a mut Checker, name: Option<Step>, value: &'a T) -> Self {
        let named = name.is_some();
        if let Some(name) = name {
            checker.enter(name);
        }
        Self {
            checker,
            value,
            message: None,
            named,
        }
    }

    /// The text of all checks that follow, instead of their own. Inside `nested`, checks keep theirs.
    pub fn message(mut self, message: impl Into<Cow<'static, str>>) -> Self {
        self.message = Some(message.into());
        self
    }

    /// Says that this value is wrong.
    pub fn fail(self, message: impl Into<Cow<'static, str>>) -> Self {
        let message = self.message.clone().unwrap_or_else(|| message.into());
        self.checker.fail(message);
        self
    }

    fn ensure(self, right: bool, message: impl FnOnce() -> Cow<'static, str>) -> Self {
        if right { self } else { self.fail(message()) }
    }

    /// It must be there: not `None`, not an empty list, and not blank text.
    ///
    /// For an `Option<String>` this only means "not `None`"; add [`not_blank`](Field::not_blank).
    pub fn required(self) -> Self
    where
        T: Present,
    {
        let right = self.value.is_present();
        self.ensure(right, || "This is required.".into())
    }

    /// Between these: `18..=120`, `0.0..1.0`, `1..`. For numbers, and all else that has an order.
    pub fn range<N>(self, range: impl RangeBounds<N>) -> Self
    where
        T: Value<N>,
        N: PartialOrd + Display,
    {
        let right = self.value.value().is_none_or(|n| range.contains(n));
        self.ensure(right, || say_range(&range))
    }

    /// So many characters of text, or items of a list: `2..=50`, `1..`, or `6` for exactly six.
    pub fn len(self, lengths: impl Lengths) -> Self
    where
        T: Length,
    {
        let (least, most) = lengths.limits();
        let right = self
            .value
            .length()
            .is_none_or(|length| (least..=most).contains(&length));
        self.ensure(right, || say_length((least, most), T::CHARACTERS))
    }

    /// Your own check: `fn(&T)`, or `fn(&str)` for text, that answers with an [`Outcome`].
    pub fn with<U: ?Sized, O: Outcome>(self, check: impl FnOnce(&U) -> O) -> Self
    where
        T: Value<U>,
    {
        match self.value.value().and_then(|value| check(value).wrong()) {
            Some(message) => self.fail(message),
            None => self,
        }
    }

    /// Checks what is inside, whose type is [`Validate`] too. Works for lists of them as well.
    pub fn nested(self) -> Self
    where
        T: Validate,
    {
        self.value.check(self.checker);
        self
    }

    /// Checks every item: `.each(|item| { item.trimmed(); })`.
    pub fn each(self, check: impl Fn(Field<'_, T::Item>)) -> Self
    where
        T: Each,
    {
        self.value.each(&mut |step, item| {
            let mut field = Field::new(self.checker, Some(step), item);
            field.message = self.message.clone();
            check(field);
        });
        self
    }
}

/// Checks for text.
impl<T: Text + ?Sized> Field<'_, T> {
    fn text(self, right: impl FnOnce(&str) -> bool, message: &'static str) -> Self {
        let right = self.value.text().is_none_or(right);
        self.ensure(right, || message.into())
    }

    /// An email address.
    pub fn email(self) -> Self {
        self.text(formats::is_email, "This is not an email address.")
    }

    /// A web address that starts with `http://` or `https://`, without a name or password in it.
    pub fn url(self) -> Self {
        self.text(formats::is_url, "This is not a web address.")
    }

    /// An IPv4 or IPv6 address.
    pub fn ip(self) -> Self {
        self.text(
            |text| text.parse::<IpAddr>().is_ok(),
            "This is not an IP address.",
        )
    }

    /// A UUID, with its four hyphens.
    pub fn uuid(self) -> Self {
        self.text(formats::is_uuid, "This is not a UUID.")
    }

    /// Nothing but letters and digits, of any language.
    pub fn alphanumeric(self) -> Self {
        self.text(
            |text| text.chars().all(char::is_alphanumeric),
            "Use only letters and digits.",
        )
    }

    /// No space at the start or the end.
    pub fn trimmed(self) -> Self {
        self.text(
            |text| text.trim().len() == text.len(),
            "Must not start or end with a space.",
        )
    }

    /// More than spaces.
    pub fn not_blank(self) -> Self {
        self.text(|text| !text.trim().is_empty(), "Must not be blank.")
    }

    /// Starts with this.
    pub fn starts_with(self, start: &str) -> Self {
        let right = self.value.text().is_none_or(|text| text.starts_with(start));
        self.ensure(right, || format!("Must start with {start:?}.").into())
    }

    /// Ends with this.
    pub fn ends_with(self, end: &str) -> Self {
        let right = self.value.text().is_none_or(|text| text.ends_with(end));
        self.ensure(right, || format!("Must end with {end:?}.").into())
    }

    /// Has this somewhere in it.
    pub fn contains(self, part: &str) -> Self {
        let right = self.value.text().is_none_or(|text| text.contains(part));
        self.ensure(right, || format!("Must contain {part:?}.").into())
    }

    /// One of these. In the attribute: `one_of("card", "cash")`.
    pub fn one_of(self, choices: &[&str]) -> Self {
        let right = self.value.text().is_none_or(|text| choices.contains(&text));
        self.ensure(right, || {
            format!("Must be one of: {}.", choices.join(", ")).into()
        })
    }

    /// The same text as another field. In the attribute: `matches(password)`.
    pub fn matches(self, name: &str, other: &(impl Text + ?Sized)) -> Self {
        let right = self
            .value
            .text()
            .is_none_or(|text| other.text() == Some(text));
        self.ensure(right, || format!("Must be the same as {name}.").into())
    }

    /// Fits a regular expression. In the attribute, `pattern("[a-z]+")` must fit the whole text;
    /// this method takes the expression as it is, so begin it with `^` and end it with `$`.
    #[cfg(feature = "regex")]
    pub fn pattern(self, pattern: &regex::Regex) -> Self {
        let right = self.value.text().is_none_or(|text| pattern.is_match(text));
        self.ensure(right, || "This does not have the right form.".into())
    }
}
