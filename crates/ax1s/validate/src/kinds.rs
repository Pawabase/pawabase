//! What a check can look at: text, things with a length, lists, and what may be missing.

use std::{
    borrow::Cow,
    collections::{BTreeMap, BTreeSet, HashMap, HashSet, VecDeque},
    fmt::Display,
    rc::Rc,
    sync::Arc,
};

use crate::Step;

/// Text, or maybe text. Write it for your own text types to use all text checks on them.
#[diagnostic::on_unimplemented(
    message = "this check is for text, and `{Self}` is not text",
    label = "not text"
)]
pub trait Text {
    /// The text, or `None` when there is none, which passes every check but `required`.
    fn text(&self) -> Option<&str>;
}

/// Something with a length: characters of a text, or items of a list.
#[diagnostic::on_unimplemented(
    message = "`len` is for text and lists, and `{Self}` is neither",
    note = "use `range` for numbers"
)]
pub trait Length {
    /// Whether it counts characters. Otherwise it counts items.
    const CHARACTERS: bool = false;

    /// The length, or `None` when there is nothing.
    fn length(&self) -> Option<usize>;
}

/// Something that may be missing.
#[diagnostic::on_unimplemented(
    message = "`required` has no meaning for `{Self}`, because it is always there",
    note = "use `Option<{Self}>` when it can be missing"
)]
pub trait Present {
    /// Whether it is there. Blank text and empty lists are not.
    fn is_present(&self) -> bool;
}

/// Something with items.
#[diagnostic::on_unimplemented(message = "`each` is for lists and maps, and `{Self}` is neither")]
pub trait Each {
    /// What it holds.
    type Item: ?Sized;

    /// Gives every item, with its place or its key.
    fn each(&self, give: &mut dyn FnMut(Step, &Self::Item));
}

/// Something that is a `U`, or maybe a `U`: an `Option<u8>` is maybe a `u8`.
#[diagnostic::on_unimplemented(message = "this check is for `{U}`, and the field is `{Self}`")]
pub trait Value<U: ?Sized> {
    /// The value, or `None` when there is none.
    fn value(&self) -> Option<&U>;
}

impl Text for str {
    fn text(&self) -> Option<&str> {
        Some(self)
    }
}

impl Text for String {
    fn text(&self) -> Option<&str> {
        Some(self)
    }
}

impl<T: Text + ?Sized + ToOwned> Text for Cow<'_, T> {
    fn text(&self) -> Option<&str> {
        (**self).text()
    }
}

impl<T: Text> Text for Option<T> {
    fn text(&self) -> Option<&str> {
        self.as_ref()?.text()
    }
}

macro_rules! text_through {
    ($($holder:ty),*) => {
        $(impl<T: Text + ?Sized> Text for $holder {
            fn text(&self) -> Option<&str> {
                (**self).text()
            }
        })*
    };
}
text_through!(&T, Box<T>, Rc<T>, Arc<T>);

macro_rules! characters {
    ($($text:ty),*) => {
        $(impl Length for $text {
            const CHARACTERS: bool = true;
            fn length(&self) -> Option<usize> {
                Some(self.chars().count())
            }
        }
        impl Present for $text {
            fn is_present(&self) -> bool {
                !self.trim().is_empty()
            }
        })*
    };
}
characters!(str, &str, String, Cow<'_, str>, Box<str>, Rc<str>, Arc<str>);

impl<T: Length> Length for Option<T> {
    const CHARACTERS: bool = T::CHARACTERS;
    fn length(&self) -> Option<usize> {
        self.as_ref()?.length()
    }
}

impl<T> Present for Option<T> {
    fn is_present(&self) -> bool {
        self.is_some()
    }
}

macro_rules! lists {
    ($([$($params:tt)*] $list:ty;)*) => {
        $(impl<$($params)*> Length for $list {
            fn length(&self) -> Option<usize> {
                Some(self.len())
            }
        }
        impl<$($params)*> Present for $list {
            fn is_present(&self) -> bool {
                !self.is_empty()
            }
        }
        impl<$($params)*> Each for $list {
            type Item = T;
            fn each(&self, give: &mut dyn FnMut(Step, &T)) {
                for (index, item) in self.iter().enumerate() {
                    give(Step::Index(index), item);
                }
            }
        })*
    };
}
lists! {
    [T] [T];
    [T] Vec<T>;
    [T] VecDeque<T>;
    [T, const N: usize] [T; N];
    [T, S] HashSet<T, S>;
    [T] BTreeSet<T>;
}

macro_rules! maps {
    ($([$($params:tt)*] $map:ty;)*) => {
        $(impl<K, $($params)*> Length for $map {
            fn length(&self) -> Option<usize> {
                Some(self.len())
            }
        }
        impl<K, $($params)*> Present for $map {
            fn is_present(&self) -> bool {
                !self.is_empty()
            }
        }
        impl<K: Display, $($params)*> Each for $map {
            type Item = T;
            fn each(&self, give: &mut dyn FnMut(Step, &T)) {
                for (key, item) in self {
                    give(Step::Name(Cow::Owned(key.to_string())), item);
                }
            }
        })*
    };
}
maps! {
    [T, S] HashMap<K, T, S>;
    [T] BTreeMap<K, T>;
}

impl<T: Each> Each for Option<T> {
    type Item = T::Item;
    fn each(&self, give: &mut dyn FnMut(Step, &T::Item)) {
        if let Some(items) = self {
            items.each(give);
        }
    }
}

impl<T: ?Sized> Value<T> for T {
    fn value(&self) -> Option<&T> {
        Some(self)
    }
}

impl<T> Value<T> for Option<T> {
    fn value(&self) -> Option<&T> {
        self.as_ref()
    }
}

macro_rules! text_values {
    ($($text:ty),*) => {
        $(impl Value<str> for $text {
            fn value(&self) -> Option<&str> {
                Some(self)
            }
        }
        impl Value<str> for Option<$text> {
            fn value(&self) -> Option<&str> {
                self.as_deref()
            }
        })*
    };
}
text_values!(String, &str, Cow<'_, str>, Box<str>, Rc<str>, Arc<str>);

impl<T> Value<[T]> for Vec<T> {
    fn value(&self) -> Option<&[T]> {
        Some(self)
    }
}

impl<T> Value<[T]> for Option<Vec<T>> {
    fn value(&self) -> Option<&[T]> {
        self.as_deref()
    }
}
