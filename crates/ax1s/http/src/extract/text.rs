//! Text from an address that becomes a number, a list or anything else that is one value.

use crate::Result;
use ax1s_core::Id;
use serde::{
    de::{
        self, DeserializeOwned, Deserializer, IntoDeserializer, Visitor, value::CowStrDeserializer,
        value::SeqDeserializer,
    },
    forward_to_deserialize_any,
};
use smallvec::SmallVec;
use std::{
    borrow::Cow,
    net::{IpAddr, Ipv4Addr, Ipv6Addr},
};

pub(crate) type Wrong = de::value::Error;

/// One value, such as a number, text or an [`Id`]. As an argument of a route it is read from the
/// part of the path with the same name, or else from after the `?`. `Option` makes it one that may
/// be missing, and `Vec` one that may be there more than once.
///
/// `#[derive(Input)]` writes it for a struct around one value and for an enum of names:
///
/// ```
/// use ax1s_http::{Input, get};
///
/// #[derive(Debug, Input)]
/// #[serde(rename_all = "lowercase")]
/// enum Sort { Newest, Oldest }
///
/// #[get("/posts")] // /posts?sort=newest
/// async fn posts(sort: Option<Sort>) -> String { format!("{sort:?}") }
/// ```
pub trait Simple: DeserializeOwned {
    /// Checks it after it was read.
    fn check(&self) -> Result {
        Ok(())
    }
}

macro_rules! simple {
    ($($type:ty)*) => {$(impl Simple for $type {})*};
}

simple! {
    bool char String f32 f64 i8 i16 i32 i64 i128 isize u8 u16 u32 u64 u128 usize
    Id IpAddr Ipv4Addr Ipv6Addr
}

impl<T: Simple> Simple for Option<T> {
    fn check(&self) -> Result {
        self.as_ref().map_or(Ok(()), T::check)
    }
}

impl<T: Simple> Simple for Vec<T> {
    fn check(&self) -> Result {
        self.iter().try_for_each(T::check)
    }
}

/// Everything that was sent under one name.
pub(crate) struct Texts<'a>(pub SmallVec<[Cow<'a, str>; 1]>);

impl<'de> Texts<'de> {
    fn one(mut self) -> Result<Text<'de>, Wrong> {
        self.0.pop().map(Text).ok_or_else(|| de::Error::custom("it is missing"))
    }
}

macro_rules! one {
    ($($method:ident)*) => {$(
        fn $method<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Wrong> {
            self.one()?.$method(visitor)
        }
    )*};
}

impl<'de> Deserializer<'de> for Texts<'de> {
    type Error = Wrong;

    one! {
        deserialize_any deserialize_bool deserialize_i8 deserialize_i16 deserialize_i32
        deserialize_i64 deserialize_i128 deserialize_u8 deserialize_u16 deserialize_u32
        deserialize_u64 deserialize_u128 deserialize_f32 deserialize_f64
    }

    fn deserialize_option<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Wrong> {
        if self.0.is_empty() { visitor.visit_none() } else { visitor.visit_some(self) }
    }

    fn deserialize_seq<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Wrong> {
        visitor.visit_seq(SeqDeserializer::new(self.0.into_iter().map(Text)))
    }

    fn deserialize_newtype_struct<V: Visitor<'de>>(
        self,
        _: &'static str,
        visitor: V,
    ) -> Result<V::Value, Wrong> {
        visitor.visit_newtype_struct(self)
    }

    fn deserialize_enum<V: Visitor<'de>>(
        self,
        name: &'static str,
        variants: &'static [&'static str],
        visitor: V,
    ) -> Result<V::Value, Wrong> {
        self.one()?.deserialize_enum(name, variants, visitor)
    }

    forward_to_deserialize_any! {
        char str string bytes byte_buf unit unit_struct tuple tuple_struct map struct
        identifier ignored_any
    }
}

/// One value: text that becomes whatever is asked for.
pub(crate) struct Text<'a>(pub Cow<'a, str>);

impl<'de> IntoDeserializer<'de, Wrong> for Text<'de> {
    type Deserializer = Self;

    fn into_deserializer(self) -> Self {
        self
    }
}

macro_rules! parse {
    ($($method:ident $visit:ident $what:literal;)*) => {$(
        fn $method<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Wrong> {
            match self.0.parse() {
                Ok(value) => visitor.$visit(value),
                Err(_) => Err(de::Error::custom(format!("{:?} is not {}", self.0, $what))),
            }
        }
    )*};
}

impl<'de> Deserializer<'de> for Text<'de> {
    type Error = Wrong;

    parse! {
        deserialize_bool visit_bool "true or false";
        deserialize_i8 visit_i8 "a whole number that fits";
        deserialize_i16 visit_i16 "a whole number that fits";
        deserialize_i32 visit_i32 "a whole number that fits";
        deserialize_i64 visit_i64 "a whole number that fits";
        deserialize_i128 visit_i128 "a whole number that fits";
        deserialize_u8 visit_u8 "a whole number that fits";
        deserialize_u16 visit_u16 "a whole number that fits";
        deserialize_u32 visit_u32 "a whole number that fits";
        deserialize_u64 visit_u64 "a whole number that fits";
        deserialize_u128 visit_u128 "a whole number that fits";
        deserialize_f32 visit_f32 "a number";
        deserialize_f64 visit_f64 "a number";
    }

    fn deserialize_any<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Wrong> {
        match self.0 {
            Cow::Borrowed(text) => visitor.visit_borrowed_str(text),
            Cow::Owned(text) => visitor.visit_string(text),
        }
    }

    fn deserialize_option<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Wrong> {
        visitor.visit_some(self)
    }

    fn deserialize_newtype_struct<V: Visitor<'de>>(
        self,
        _: &'static str,
        visitor: V,
    ) -> Result<V::Value, Wrong> {
        visitor.visit_newtype_struct(self)
    }

    fn deserialize_enum<V: Visitor<'de>>(
        self,
        name: &'static str,
        variants: &'static [&'static str],
        visitor: V,
    ) -> Result<V::Value, Wrong> {
        CowStrDeserializer::new(self.0).deserialize_enum(name, variants, visitor)
    }

    forward_to_deserialize_any! {
        char str string bytes byte_buf unit unit_struct seq tuple tuple_struct map struct
        identifier ignored_any
    }
}
