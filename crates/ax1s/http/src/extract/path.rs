//! The parts of the path that have a name.

use super::FromParts;
use crate::{Error, Result, context};
use http::request::Parts;
use percent_encoding::percent_decode_str;
use serde::{
    de::{
        self, DeserializeOwned, Deserializer, IntoDeserializer, Visitor, value::CowStrDeserializer,
        value::MapDeserializer, value::SeqDeserializer,
    },
    forward_to_deserialize_any,
};
use smallvec::SmallVec;
use std::borrow::Cow;

/// The parts of the path between braces: one value, a tuple in the same order, or a struct with
/// the same names.
///
/// ```
/// use ax1s_http::{App, Path};
///
/// async fn show(Path(id): Path<u64>) -> String { format!("user {id}") }
/// async fn post(Path((user, post)): Path<(u64, String)>) -> String { format!("{user}: {post}") }
///
/// let app = App::new().get("/users/{id}", show).get("/users/{user}/posts/{post}", post);
/// ```
#[derive(Debug, Clone, Copy)]
pub struct Path<T>(pub T);

impl<T: DeserializeOwned> FromParts for Path<T> {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let path = parts.uri.path();
        let mut params = Params::new();
        if let Some(context) = context::of(parts)
            && let Some(route) = &context.route
        {
            for (name, (from, to)) in route.names.iter().zip(&context.params) {
                let raw = &path[*from as usize..*to as usize];
                let text = percent_decode_str(raw).decode_utf8().map_err(|_| {
                    Error::invalid(format!("`{name}` in the address is not text in UTF-8."))
                })?;
                params.push((name, Text(text)));
            }
        }
        T::deserialize(Reader(params)).map(Path).map_err(|error| {
            Error::invalid(format!("The address is not right: {error}.")).code("invalid_path")
        })
    }
}

type Params<'a> = SmallVec<[(&'a str, Text<'a>); 4]>;
type Wrong = de::value::Error;

struct Reader<'a>(Params<'a>);

impl<'a> Reader<'a> {
    /// The value, when there is only one.
    fn only(mut self) -> Result<Text<'a>, Wrong> {
        match (self.0.pop(), self.0.len()) {
            (Some((_, value)), 0) => Ok(value),
            (_, others) => Err(de::Error::custom(format!(
                "one value was asked for, and the route has {}",
                if others == 0 { 0 } else { others + 1 }
            ))),
        }
    }
}

macro_rules! only {
    ($($method:ident)*) => {$(
        fn $method<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Wrong> {
            self.only()?.$method(visitor)
        }
    )*};
}

impl<'de> Deserializer<'de> for Reader<'de> {
    type Error = Wrong;

    only! {
        deserialize_any deserialize_bool deserialize_i8 deserialize_i16 deserialize_i32
        deserialize_i64 deserialize_i128 deserialize_u8 deserialize_u16 deserialize_u32
        deserialize_u64 deserialize_u128 deserialize_f32 deserialize_f64 deserialize_char
        deserialize_str deserialize_string deserialize_bytes deserialize_byte_buf
        deserialize_option deserialize_identifier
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
        self.only()?.deserialize_enum(name, variants, visitor)
    }

    fn deserialize_seq<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Wrong> {
        visitor.visit_seq(SeqDeserializer::new(self.0.into_iter().map(|(_, value)| value)))
    }

    fn deserialize_tuple<V: Visitor<'de>>(
        self,
        size: usize,
        visitor: V,
    ) -> Result<V::Value, Wrong> {
        if size != self.0.len() {
            return Err(de::Error::custom(format!(
                "{size} values were asked for, and the route has {}",
                self.0.len()
            )));
        }
        self.deserialize_seq(visitor)
    }

    fn deserialize_tuple_struct<V: Visitor<'de>>(
        self,
        _: &'static str,
        size: usize,
        visitor: V,
    ) -> Result<V::Value, Wrong> {
        self.deserialize_tuple(size, visitor)
    }

    fn deserialize_map<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Wrong> {
        visitor.visit_map(MapDeserializer::new(self.0.into_iter()))
    }

    fn deserialize_struct<V: Visitor<'de>>(
        self,
        _: &'static str,
        _: &'static [&'static str],
        visitor: V,
    ) -> Result<V::Value, Wrong> {
        self.deserialize_map(visitor)
    }

    fn deserialize_unit<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Wrong> {
        visitor.visit_unit()
    }

    fn deserialize_unit_struct<V: Visitor<'de>>(
        self,
        _: &'static str,
        visitor: V,
    ) -> Result<V::Value, Wrong> {
        visitor.visit_unit()
    }

    fn deserialize_ignored_any<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Wrong> {
        visitor.visit_unit()
    }
}

/// One value: text that becomes whatever is asked for.
struct Text<'a>(Cow<'a, str>);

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
