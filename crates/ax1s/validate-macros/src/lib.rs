//! The macros of ax1s-validate. Use that package instead of this one.

mod checks;
mod expand;
mod names;

use proc_macro::TokenStream;
use syn::{DeriveInput, parse_macro_input};

/// See `ax1s_validate::Validate`.
#[proc_macro_derive(Validate, attributes(check))]
pub fn validate(input: TokenStream) -> TokenStream {
    let input = parse_macro_input!(input as DeriveInput);
    expand::expand(&input)
        .unwrap_or_else(syn::Error::into_compile_error)
        .into()
}
