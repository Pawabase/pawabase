//! The macros of `ax1s-db`. Use that package instead of this one.

mod derive;
mod query;

use proc_macro::TokenStream;

/// SQL with values between braces: `sql!("select * from users where id = {id}")`.
///
/// Anything that is an expression can stand there: `{user.id}`, `{list(ids)}`, `{Json(&tags)}`.
/// Values are borrowed, never moved. Write `{{` and `}}` for a brace of the SQL itself.
#[proc_macro]
pub fn sql(input: TokenStream) -> TokenStream {
    query::expand(input.into()).unwrap_or_else(|error| error.to_compile_error()).into()
}

/// Reads a row into a struct, by the names of its fields.
///
/// `#[col(rename = "…")]`, `#[col(json)]` and `#[col(default)]` change how a field is read.
#[proc_macro_derive(Row, attributes(col))]
pub fn row(input: TokenStream) -> TokenStream {
    derive::row(input.into()).unwrap_or_else(|error| error.to_compile_error()).into()
}

/// Puts a struct in a table with `db.insert(…)`, by the names of its fields.
///
/// `#[col(rename = "…")]`, `#[col(json)]` and `#[col(skip)]` change how a field is written.
#[proc_macro_derive(Insert, attributes(col))]
pub fn insert(input: TokenStream) -> TokenStream {
    derive::insert(input.into()).unwrap_or_else(|error| error.to_compile_error()).into()
}
