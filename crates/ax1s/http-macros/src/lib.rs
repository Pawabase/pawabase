//! The macros of ax1s-http. Use that package instead of this one.

mod input;
mod options;
mod route;
mod routes;

use proc_macro::TokenStream;
use syn::{Error, parse_macro_input};

macro_rules! methods {
    ($($name:ident $method:ident;)*) => {$(
        /// See the function of the same name in `ax1s_http`.
        #[proc_macro_attribute]
        pub fn $name(arguments: TokenStream, function: TokenStream) -> TokenStream {
            let written = route::with_method(stringify!($method), arguments.into());
            done(written.and_then(|written| route::expand(written, function.into())))
        }
    )*};
}

methods! {
    get GET;
    post POST;
    put PUT;
    patch PATCH;
    delete DELETE;
    head HEAD;
}

/// See `ax1s_http::any`.
#[proc_macro_attribute]
pub fn any(arguments: TokenStream, function: TokenStream) -> TokenStream {
    let written = route::with_any(arguments.into());
    done(written.and_then(|written| route::expand(written, function.into())))
}

/// See `ax1s_http::route`.
#[proc_macro_attribute]
pub fn route(arguments: TokenStream, function: TokenStream) -> TokenStream {
    let written = parse_macro_input!(arguments as route::Written);
    done(route::expand(written, function.into()))
}

/// See `ax1s_realtime::ws`.
#[proc_macro_attribute]
pub fn ws(arguments: TokenStream, function: TokenStream) -> TokenStream {
    let written = route::with_socket(arguments.into());
    done(written.and_then(|written| route::expand(written, function.into())))
}

/// See `ax1s_http::routes`.
#[proc_macro]
pub fn routes(list: TokenStream) -> TokenStream {
    parse_macro_input!(list as routes::List).write().into()
}

/// See `ax1s_http::options`.
#[proc_macro]
pub fn options(list: TokenStream) -> TokenStream {
    done(options::expand(list.into()))
}

/// See `ax1s_http::Input`.
#[proc_macro_derive(Input, attributes(serde, check))]
pub fn input(item: TokenStream) -> TokenStream {
    done(input::expand(&parse_macro_input!(item)))
}

fn done(written: syn::Result<proc_macro2::TokenStream>) -> TokenStream {
    written.unwrap_or_else(Error::into_compile_error).into()
}
