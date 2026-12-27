//! `options! { routes: [show], share: [db], max_body: "5mb" }`

use crate::routes::List;
use proc_macro2::TokenStream;
use quote::{ToTokens, quote, quote_spanned};
use syn::{
    Error, Expr, ExprArray, Ident, Result, Token, braced,
    parse::{ParseStream, Parser},
    punctuated::Punctuated,
    spanned::Spanned,
    token::{Brace, Bracket},
};

const NAMES: [&str; 10] = [
    "routes",
    "groups",
    "with",
    "share",
    "wrap",
    "fallback",
    "max_body",
    "max_connections",
    "drain",
    "tls",
];

pub fn expand(list: TokenStream) -> Result<TokenStream> {
    options.parse2(list)
}

fn options(input: ParseStream) -> Result<TokenStream> {
    let mut calls = TokenStream::new();
    let mut seen = Vec::new();
    while !input.is_empty() {
        let name: Ident = input.parse()?;
        let text = name.to_string();
        if !NAMES.contains(&text.as_str()) {
            return Err(Error::new(name.span(), unknown(&text)));
        }
        if seen.contains(&text) {
            return Err(Error::new(name.span(), format!("`{text}` is here twice.")));
        }
        seen.push(text.clone());
        // `drain,` is short for `drain: drain,`.
        if input.is_empty() || input.peek(Token![,]) {
            calls.extend(one(&name, &syn::parse_quote!(#name))?);
        } else {
            input.parse::<Token![:]>()?;
            calls.extend(match text.as_str() {
                "groups" => groups(input)?,
                _ => one(&name, &input.parse()?)?,
            });
        }
        if !input.is_empty() {
            input.parse::<Token![,]>()?;
        }
    }
    Ok(quote!(::ax1s_http::Options::new() #calls))
}

fn one(name: &Ident, value: &Expr) -> Result<TokenStream> {
    let span = name.span();
    Ok(match (name.to_string().as_str(), value) {
        ("routes", value) => {
            let routes = routes(value);
            quote_spanned!(span=> .routes(#routes))
        }
        ("share" | "wrap" | "with", Expr::Array(ExprArray { elems, .. })) => {
            let values = elems.iter();
            quote_spanned!(span=> #(.#name(#values))*)
        }
        ("share" | "wrap" | "with", _) => {
            let example = format!("Write a list: `{name}: [{}]`.", value.to_token_stream());
            return Err(Error::new(value.span(), example));
        }
        _ => quote_spanned!(span=> .#name(#value)),
    })
}

/// `[list, show]`, or something that is `Routes` already.
fn routes(value: &Expr) -> TokenStream {
    match value {
        Expr::Array(ExprArray { elems, .. }) => List::from(elems.clone()).write(),
        other => other.to_token_stream(),
    }
}

/// `{ "/admin": admin::routes(), "/users": [list, show] }`
fn groups(input: ParseStream) -> Result<TokenStream> {
    if !input.peek(Brace) {
        let text = "Write `groups: { \"/admin\": admin::routes() }`.";
        return Err(match input.peek(Bracket) {
            true => input.error(text),
            false => Error::new(input.span(), text),
        });
    }
    let inside;
    braced!(inside in input);
    let group = |input: ParseStream| {
        let path: Expr = input.parse()?;
        input.parse::<Token![:]>()?;
        let routes = routes(&input.parse()?);
        Ok(quote!(.group(#path, #routes)))
    };
    let groups = Punctuated::<_, Token![,]>::parse_terminated_with(&inside, group)?;
    let groups = groups.iter();
    Ok(quote!(#(#groups)*))
}

fn unknown(name: &str) -> String {
    let near = NAMES.iter().map(|known| (distance(known, name), known)).min();
    match near {
        Some((far, known)) if far <= 3 => {
            format!("There is no option `{name}`. Did you mean `{known}`?")
        }
        _ => format!("There is no option `{name}`. There are: {}.", NAMES.join(", ")),
    }
}

/// How many letters have to change to make one word the other.
fn distance(a: &str, b: &str) -> usize {
    let b: Vec<char> = b.chars().collect();
    let mut row: Vec<usize> = (0..=b.len()).collect();
    for (i, x) in a.chars().enumerate() {
        let mut corner = row[0];
        row[0] = i + 1;
        for (j, y) in b.iter().enumerate() {
            let change = corner + usize::from(x != *y);
            corner = row[j + 1];
            row[j + 1] = change.min(corner + 1).min(row[j] + 1);
        }
    }
    row[b.len()]
}
