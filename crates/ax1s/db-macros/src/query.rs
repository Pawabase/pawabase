//! Takes the text of a query apart, when you compile.

use proc_macro2::TokenStream;
use quote::quote;
use syn::{Error, Expr, LitStr, Result};

pub fn expand(input: TokenStream) -> Result<TokenStream> {
    let literal: LitStr = syn::parse2(input).map_err(|error| {
        Error::new(
            error.span(),
            "sql! takes one text. For text made while running, use Sql::raw(…).",
        )
    })?;
    let text = literal.value();
    let wrong = |message: &str| Error::new(literal.span(), message);

    let mut steps = Vec::new();
    let mut plain = String::new();
    let mut rest = text.as_str();
    while let Some(at) = rest.find(['{', '}']) {
        plain.push_str(&rest[..at]);
        let (brace, after) = rest[at..].split_at(1);
        if let Some(after) = after.strip_prefix(brace) {
            plain.push_str(brace);
            rest = after;
            continue;
        }
        if brace == "}" {
            return Err(wrong("There is a `}` without a `{`. For a brace of the SQL, write `}}`."));
        }
        let end = end(after).ok_or_else(|| {
            wrong("There is a `{` without a `}`. For a brace of the SQL, write `{{`.")
        })?;
        let value = after[..end].trim();
        if value.is_empty() {
            return Err(wrong("Put a value between the braces, such as `{id}`."));
        }
        let value: Expr = LitStr::new(value, literal.span()).parse().map_err(|_| {
            wrong(&format!(
                "`{{{value}}}` is not a value. For braces of the SQL itself, write `{{{{` and `}}}}`."
            ))
        })?;
        if !plain.is_empty() {
            steps.push(quote!(query.text(#plain);));
            plain.clear();
        }
        steps.push(quote!(::ax1s_db::Bind::bind(&(#value), &mut query);));
        rest = &after[end + 1..];
    }
    plain.push_str(rest);

    if steps.is_empty() {
        return Ok(quote!(::ax1s_db::Sql::raw(#plain)));
    }
    if !plain.is_empty() {
        steps.push(quote!(query.text(#plain);));
    }
    Ok(quote!({
        let mut query = ::ax1s_db::Sql::default();
        #(#steps)*
        query
    }))
}

/// Where the brace that was opened is closed, past braces and texts inside.
fn end(text: &str) -> Option<usize> {
    let mut depth = 0;
    let mut quoted = false;
    let mut escaped = false;
    for (i, c) in text.char_indices() {
        match c {
            _ if escaped => escaped = false,
            '\\' if quoted => escaped = true,
            '"' => quoted = !quoted,
            '{' if !quoted => depth += 1,
            '}' if !quoted && depth == 0 => return Some(i),
            '}' if !quoted => depth -= 1,
            _ => {}
        }
    }
    None
}
