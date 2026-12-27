//! Functions that answer requests.

use crate::{
    FromParts, FromRequest, IntoResponse, Request, Response, chain::Answering, shared::Needs,
};
use std::marker::PhantomData;

/// A function that answers a request. Up to eight arguments, each of which reads a part of it.
///
/// All of them are [`FromParts`]; the last may also take the body, such as [`Json`](crate::Json).
#[diagnostic::on_unimplemented(
    message = "this function cannot answer a request",
    label = "not a handler",
    note = "it has to be `async`, and return something that is `IntoResponse`",
    note = "every argument has to read a part of the request: `Path`, `Query`, `Use`, …",
    note = "an argument that takes the body, such as `Json`, `Form` or `Body`, has to be the last"
)]
pub trait Handler<Arguments>: Send + Sync + 'static {
    /// Answers.
    fn call(&self, req: Request) -> impl Future<Output = Response> + Send;

    /// What the arguments need from the app.
    fn needs(needs: &mut Needs);
}

impl<F, Later, Answer> Handler<()> for F
where
    F: Fn() -> Later + Send + Sync + 'static,
    Later: Future<Output = Answer> + Send,
    Answer: IntoResponse,
{
    async fn call(&self, _: Request) -> Response {
        self().await.into_response()
    }

    fn needs(_: &mut Needs) {}
}

macro_rules! handlers {
    ($(($($part:ident)*) $last:ident;)*) => {$(
        #[allow(non_snake_case)]
        impl<F, Later, Answer, Via, $($part,)* $last> Handler<(Via, $($part,)* $last)> for F
        where
            F: Fn($($part,)* $last) -> Later + Send + Sync + 'static,
            Later: Future<Output = Answer> + Send,
            Answer: IntoResponse,
            $($part: FromParts + Send,)*
            $last: FromRequest<Via> + Send,
        {
            #[allow(unused_mut)]
            async fn call(&self, req: Request) -> Response {
                let (mut parts, body) = req.into_parts();
                $(let $part = match $part::from_parts(&mut parts).await {
                    Ok(value) => value,
                    Err(error) => return error.into_response(),
                };)*
                let $last = match $last::from_request(Request::from_parts(parts, body)).await {
                    Ok(value) => value,
                    Err(error) => return error.into_response(),
                };
                self($($part,)* $last).await.into_response()
            }

            fn needs(needs: &mut Needs) {
                $($part::needs(needs);)*
                $last::needs(needs);
            }
        }
    )*};
}

handlers! {
    () A;
    (A) B;
    (A B) C;
    (A B C) D;
    (A B C D) E;
    (A B C D E) G;
    (A B C D E G) H;
    (A B C D E G H) I;
}

/// A [`Handler`] whose type is forgotten.
pub(crate) trait Endpoint: Send + Sync {
    fn call(&self, req: Request) -> Answering<'_>;
}

pub(crate) struct Known<H, Arguments>(pub H, pub PhantomData<fn() -> Arguments>);

impl<Arguments: 'static, H: Handler<Arguments>> Endpoint for Known<H, Arguments> {
    fn call(&self, req: Request) -> Answering<'_> {
        Box::pin(self.0.call(req))
    }
}
