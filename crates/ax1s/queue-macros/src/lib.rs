//! The macros of ax1s-queue.

use proc_macro::TokenStream;
use proc_macro2::{Span, TokenStream as Tokens};
use quote::quote;
use syn::{Data, DeriveInput, Error, LitInt, LitStr, Result, parse_macro_input};

/// The longest name of a job or a queue, in bytes. The stores count on it.
const LONGEST: usize = 100;

/// Makes a struct or an enum something the queue can keep.
///
/// It also needs serde's `Serialize` and `Deserialize`. All options may be left out:
///
/// ```ignore
/// #[derive(Serialize, Deserialize, Job)]
/// #[job(name = "welcome", queue = "mail", retries = 5, timeout = "30s")]
/// struct WelcomeEmail { to: String }
/// ```
#[proc_macro_derive(Job, attributes(job))]
pub fn job(input: TokenStream) -> TokenStream {
    let input = parse_macro_input!(input as DeriveInput);
    expand(&input).unwrap_or_else(Error::into_compile_error).into()
}

fn expand(input: &DeriveInput) -> Result<Tokens> {
    if let Data::Union(data) = &input.data {
        return Err(Error::new(data.union_token.span, "A union cannot be a job."));
    }
    if let Some(parameter) = input.generics.params.first() {
        return Err(Error::new_spanned(
            parameter,
            "A job cannot be generic: its name has to say exactly what it is.",
        ));
    }

    let mut name = LitStr::new(&input.ident.to_string(), input.ident.span());
    let mut rest = Vec::new();
    for attribute in input.attrs.iter().filter(|attribute| attribute.path().is_ident("job")) {
        attribute.parse_nested_meta(|meta| {
            if meta.path.is_ident("name") {
                name = text(meta.value()?.parse()?)?;
            } else if meta.path.is_ident("queue") {
                let queue = text(meta.value()?.parse()?)?;
                rest.push(quote!(const QUEUE: &'static str = #queue;));
            } else if meta.path.is_ident("retries") {
                let retries: LitInt = meta.value()?.parse()?;
                retries.base10_parse::<u16>()?;
                rest.push(quote!(const RETRIES: u16 = #retries;));
            } else if meta.path.is_ident("timeout") {
                let millis = duration(&meta.value()?.parse()?)?;
                rest.push(quote! {
                    const TIMEOUT: ::core::option::Option<::core::time::Duration> =
                        ::core::option::Option::Some(::core::time::Duration::from_millis(#millis));
                });
            } else {
                return Err(meta.error("Use name, queue, retries or timeout."));
            }
            Ok(())
        })?;
    }

    let ident = &input.ident;
    Ok(quote! {
        #[automatically_derived]
        impl ::ax1s_queue::Job for #ident {
            const NAME: &'static str = #name;
            #(#rest)*
        }
    })
}

fn text(literal: LitStr) -> Result<LitStr> {
    let value = literal.value();
    if value.is_empty() || value.len() > LONGEST || value.chars().any(char::is_control) {
        let message = format!("Write 1 to {LONGEST} bytes, on one line.");
        return Err(Error::new(literal.span(), message));
    }
    Ok(literal)
}

fn duration(literal: &LitStr) -> Result<u64> {
    let fail = |message: String, span: Span| Error::new(span, message);
    let time = ax1s_core::duration::parse(&literal.value())
        .map_err(|error| fail(error.to_string(), literal.span()))?;
    match u64::try_from(time.as_millis()) {
        Ok(millis) if millis > 0 => Ok(millis),
        _ => Err(fail("This is not a useful timeout.".into(), literal.span())),
    }
}
