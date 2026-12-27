//! Finds out where an argument comes from by its type. For the macros only.
//!
//! `(&&&&&Pick::<T>::new()).read(…)` finds the first trait below that `T` fits, since the compiler
//! takes away one `&` at a time. All of it is decided while compiling, and costs nothing later.

use crate::{
    Body, Error, FromParts, FromRequest, Input, Needs, Request, Result, Simple, context,
    extract::{Texts, named, query},
    json,
    shared::has_body,
};
use http::request::Parts;
use serde::de::DeserializeOwned;
use std::{borrow::Cow, marker::PhantomData, mem};

/// A request while its arguments are read.
pub struct Asked {
    parts: Parts,
    body: Body,
}

impl Asked {
    pub fn new(req: Request) -> Self {
        let (parts, body) = req.into_parts();
        Self { parts, body }
    }

    /// Something that is not an argument itself.
    pub async fn part<T: FromParts>(&mut self) -> Result<T> {
        T::from_parts(&mut self.parts).await
    }

    /// The whole request. What comes after it may still want the head, so it gets a copy then.
    fn request(&mut self, last: bool) -> Request {
        let parts = match last {
            true => mem::replace(&mut self.parts, Request::default().into_parts().0),
            false => self.parts.clone(),
        };
        Request::from_parts(parts, mem::take(&mut self.body))
    }
}

pub struct Pick<T>(PhantomData<fn() -> T>);

impl<T> Pick<T> {
    #[allow(clippy::new_without_default)]
    pub const fn new() -> Self {
        Self(PhantomData)
    }
}

/// How each kind of argument is read, and what it needs.
macro_rules! kinds {
    ($($(#[$doc:meta])* $name:ident: $bound:path, $on:ty,
        |$asked:ident, $arg:ident, $last:ident| $read:expr, |$needs:ident| $need:expr;)*) => {$(
        $(#[$doc])*
        pub trait $name<T> {
            fn read(
                &self,
                asked: &mut Asked,
                name: &str,
                last: bool,
            ) -> impl Future<Output = Result<T>> + Send;

            fn needs(&self, needs: &mut Needs, name: &str);
        }

        impl<T: $bound> $name<T> for $on {
            #[allow(unused_variables)]
            async fn read(&self, $asked: &mut Asked, $arg: &str, $last: bool) -> Result<T> {
                $read
            }

            #[allow(unused_variables)]
            fn needs(&self, $needs: &mut Needs, _: &str) {
                $need
            }
        }
    )*};
}

kinds! {
    /// A number, text, …: from the path if the route has that name, or else from after the `?`.
    ByText: Simple, &&&&Pick<T>, |asked, name, last| text(&asked.parts, name), |needs| ();
    /// A struct with `#[derive(Input)]`.
    ByInput: Input, &&&Pick<T>, |asked, name, last| input(asked).await, |needs| needs.input();
    /// `Path`, `Query`, `Given`, `HeaderMap`, …
    ByParts: FromParts, &&Pick<T>,
        |asked, name, last| T::from_parts(&mut asked.parts).await, |needs| T::needs(needs);
    /// `Body`, `Bytes`, `Form`, `Json`, …
    ByRequest: FromRequest, &Pick<T>,
        |asked, name, last| T::from_request(asked.request(last)).await,
        |needs| { needs.bodies += 1; T::needs(needs) };
}

/// What the app shares.
#[diagnostic::on_unimplemented(
    message = "a route cannot have a `{Self}` as an argument",
    note = "if it comes with the request, write `#[derive(Input)]` above `{Self}`",
    note = "if the app shares it, it needs `#[derive(Clone)]`, or put it in an `Arc`"
)]
pub trait Share: Clone + Send + Sync + 'static {}

#[diagnostic::do_not_recommend]
impl<T: Clone + Send + Sync + 'static> Share for T {}

/// Everything else.
pub trait ByShare<T> {
    fn read(&self, asked: &mut Asked, _: &str, _: bool) -> impl Future<Output = Result<T>> + Send
    where
        T: Share;

    fn needs(&self, needs: &mut Needs, name: &str)
    where
        T: Share;
}

impl<T> ByShare<T> for Pick<T> {
    async fn read(&self, asked: &mut Asked, _: &str, _: bool) -> Result<T>
    where
        T: Share,
    {
        let shared = context::of(&asked.parts).and_then(|context| context.shared.get::<T>());
        // The app checked this when it started.
        shared.cloned().ok_or_else(|| Error::internal("The app does not share this."))
    }

    fn needs(&self, needs: &mut Needs, _: &str)
    where
        T: Share,
    {
        needs.push::<T>(true);
    }
}

/// The same for an argument whose name is in the path.
pub struct InPath<T>(PhantomData<fn() -> T>);

impl<T> InPath<T> {
    #[allow(clippy::new_without_default)]
    pub const fn new() -> Self {
        Self(PhantomData)
    }
}

kinds! {
    /// What can also stand after a `?`.
    TextInPath: Simple, &InPath<T>, |asked, name, last| text(&asked.parts, name), |needs| ();
    /// What another library made to be read by serde, such as a `Uuid`.
    AnyInPath: DeserializeOwned, InPath<T>,
        |asked, name, last| parse(&asked.parts, name), |needs| ();
}

fn text<T: Simple>(parts: &Parts, name: &str) -> Result<T> {
    let value: T = parse(parts, name)?;
    value.check()?;
    Ok(value)
}

fn parse<T: DeserializeOwned>(parts: &Parts, name: &str) -> Result<T> {
    let (texts, code): (_, _) = match named(parts, name)? {
        Some(text) => (Texts([text].into_iter().collect()), "invalid_path"),
        None => {
            let query = parts.uri.query().unwrap_or_default();
            let sent = form_urlencoded::parse(query.as_bytes());
            let same = sent.filter(|(key, _)| key == name).map(|(_, value): (_, Cow<str>)| value);
            (Texts(same.collect()), "invalid_query")
        }
    };
    T::deserialize(texts).map_err(|error| {
        Error::invalid(format!("`{name}` in the address is not right: {error}.")).code(code)
    })
}

async fn input<T: Input>(asked: &mut Asked) -> Result<T> {
    let value: T = match has_body(&asked.parts.method) {
        true => json::read(&asked.parts.headers, mem::take(&mut asked.body)).await?,
        false => query(&asked.parts)?,
    };
    value.validate()?;
    Ok(value)
}
