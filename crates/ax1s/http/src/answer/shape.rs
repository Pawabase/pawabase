//! Turns whatever a route returns into an answer, by its type. For the macros only.
//!
//! It works like `pick`: the first trait below that fits is taken, while compiling.

use super::IntoResponse;
use crate::{Error, Json, Response, Status};
use serde::Serialize;
use std::marker::PhantomData;

pub struct Shape<T>(PhantomData<fn() -> T>);

impl<T> Shape<T> {
    /// The shape of this value. It does not keep the value.
    pub fn of(_: &T) -> Self {
        Self(PhantomData)
    }
}

macro_rules! shapes {
    ($($(#[$doc:meta])* $name:ident {
        $([$($generic:tt)*] $on:ty: $type:ty => |$value:ident| $answer:expr;)*
    })*) => {$(
        $(#[$doc])*
        pub trait $name<T> {
            fn answer(&self, value: T) -> Response;
        }

        $(impl<$($generic)*> $name<$type> for $on {
            fn answer(&self, $value: $type) -> Response {
                $answer
            }
        })*
    )*};
}

shapes! {
    /// Nothing: 204.
    Empty {
        [] &&&&&&Shape<()>: () => |_value| Status::NO_CONTENT.into_response();
        [E: IntoResponse] &&&&&&Shape<Result<(), E>>: Result<(), E> => |value| match value {
            Ok(()) => Status::NO_CONTENT.into_response(),
            Err(error) => error.into_response(),
        };
    }
    /// What is an answer already: text, bytes, `Json`, `Html`, a status, …
    Ready {
        [T: IntoResponse] &&&&&Shape<T>: T => |value| value.into_response();
    }
    /// An answer that may be missing: 404.
    MaybeReady {
        [T: IntoResponse] &&&&Shape<Option<T>>: Option<T> => |value| found(value);
        [T: IntoResponse, E: IntoResponse] &&&&Shape<Result<Option<T>, E>>:
            Result<Option<T>, E> => |value| value.map(found).into_response();
    }
    /// Data that may be missing: 404.
    Maybe {
        [T: Serialize] &&&Shape<Option<T>>: Option<T> => |value| found(value.map(Json));
        [T: Serialize, E: IntoResponse] &&&Shape<Result<Option<T>, E>>:
            Result<Option<T>, E> => |value| value.map(|value| found(value.map(Json))).into_response();
    }
    /// Data with a status in front.
    WithStatus {
        [T: Serialize] &&Shape<(Status, T)>:
            (Status, T) => |value| (value.0, Json(value.1)).into_response();
        [T: Serialize, E: IntoResponse] &&Shape<Result<(Status, T), E>>:
            Result<(Status, T), E> => |value| value.map(|(status, value)| (status, Json(value))).into_response();
    }
    /// Data, or what went wrong.
    Tried {
        [T: Serialize, E: IntoResponse] &Shape<Result<T, E>>:
            Result<T, E> => |value| value.map(Json).into_response();
    }
}

/// Anything serde can write.
#[diagnostic::on_unimplemented(
    message = "a route cannot answer with `{Self}`",
    note = "data has to have `#[derive(Serialize)]`, also inside a `Result`, a `Vec` or an `Option`",
    note = "or return text, a `Status`, or something else that is `IntoResponse`"
)]
pub trait Data {
    #[doc(hidden)]
    fn json(self) -> Response;
}

#[diagnostic::do_not_recommend]
impl<T: Serialize> Data for T {
    fn json(self) -> Response {
        Json(self).into_response()
    }
}

/// Data.
pub trait Values<T> {
    fn answer(&self, value: T) -> Response
    where
        T: Data;
}

impl<T> Values<T> for Shape<T> {
    fn answer(&self, value: T) -> Response
    where
        T: Data,
    {
        value.json()
    }
}

fn found(value: Option<impl IntoResponse>) -> Response {
    match value {
        Some(value) => value.into_response(),
        None => Error::not_found("There is nothing here.").into_response(),
    }
}

/// `#[post("/users", status = 201)]`, which is for when it goes well.
pub fn with_status(mut answer: Response, status: u16) -> Response {
    if answer.status().is_success()
        && let Ok(status) = Status::from_u16(status)
    {
        *answer.status_mut() = status;
    }
    answer
}
