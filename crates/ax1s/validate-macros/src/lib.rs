//! The macros of ax1s-validate. Use that package instead of this one.

mod checks;
mod expand;
mod names;

use proc_macro::TokenStream;
use proc_macro2::{Group, TokenStream as Tokens, TokenTree};
use quote::quote;
use syn::{DeriveInput, parse_macro_input};

/// See `ax1s_validate::Validate`.
#[proc_macro_derive(Validate, attributes(check))]
pub fn validate(input: TokenStream) -> TokenStream {
    let input = parse_macro_input!(input as DeriveInput);
    expand::expand(&input).unwrap_or_else(syn::Error::into_compile_error).into()
}

/// The same for `#[derive(ax1s_http::Input)]`, whose users do not have ax1s-validate themselves.
#[doc(hidden)]
#[proc_macro]
pub fn __validate_in_http(input: TokenStream) -> TokenStream {
    let input = parse_macro_input!(input as DeriveInput);
    through_http(expand::expand(&input).unwrap_or_else(syn::Error::into_compile_error)).into()
}

fn through_http(tokens: Tokens) -> Tokens {
    let through = |token| match token {
        TokenTree::Ident(name) if name == "ax1s_validate" => {
            quote!(ax1s_http::__private::validate)
        }
        TokenTree::Group(group) => {
            let mut inside = Group::new(group.delimiter(), through_http(group.stream()));
            inside.set_span(group.span());
            TokenTree::Group(inside).into()
        }
        other => other.into(),
    };
    tokens.into_iter().flat_map(|token| -> Tokens { through(token) }).collect()
}
