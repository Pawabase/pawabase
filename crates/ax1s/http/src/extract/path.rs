//! The parts of the path that have a name.

use super::{
    FromParts,
    text::{Text, Wrong},
};
use crate::{Error, Result, context};
use http::request::Parts;
use percent_encoding::percent_decode_str;
use serde::de::{
    self, DeserializeOwned, Deserializer, Visitor, value::MapDeserializer, value::SeqDeserializer,
};
use smallvec::SmallVec;
use std::borrow::Cow;

/// The parts of the path between braces: one value, a tuple in the same order, or a struct with
/// the same names. A route rarely needs it: an argument with the name of a part gets that part.
///
/// ```
/// use ax1s_http::{Path, get};
///
/// #[get("/users/{user}/posts/{post}")]
/// async fn show(Path((user, post)): Path<(u64, String)>) -> String {
///     format!("{user}: {post}")
/// }
/// ```
#[derive(Debug, Clone, Copy)]
pub struct Path<T>(pub T);

impl<T: DeserializeOwned> FromParts for Path<T> {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let params = raw(parts).map(|(name, raw)| Ok((name, Text(decoded(name, raw)?))));
        let params = params.collect::<Result<Params>>()?;
        T::deserialize(Reader(params)).map(Path).map_err(|error| {
            Error::invalid(format!("The address is not right: {error}.")).code("invalid_path")
        })
    }
}

/// The names in the route, and what stands there in the address.
fn raw(parts: &Parts) -> impl Iterator<Item = (&str, &str)> {
    let path = parts.uri.path();
    let context = context::of(parts);
    let route = context.and_then(|context| Some((context.route.as_ref()?, &context.params)));
    let both = route.map(|(route, params)| route.names.iter().zip(params));
    both.into_iter()
        .flatten()
        .map(move |(name, (from, to))| (name.as_str(), &path[*from as usize..*to as usize]))
}

fn decoded<'a>(name: &str, raw: &'a str) -> Result<Cow<'a, str>> {
    percent_decode_str(raw)
        .decode_utf8()
        .map_err(|_| Error::invalid(format!("`{name}` in the address is not text in UTF-8.")))
}

/// One part of the path by its name, when the route has it.
pub(crate) fn named<'a>(parts: &'a Parts, name: &str) -> Result<Option<Cow<'a, str>>> {
    let found = raw(parts).find(|(known, _)| *known == name);
    found.map(|(_, raw)| decoded(name, raw)).transpose()
}

type Params<'a> = SmallVec<[(&'a str, Text<'a>); 4]>;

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
