//! Turns what is written in `#[check(...)]` into calls of methods.
//!
//! `name(a, b)` becomes `.name(a, b)`. Only the few that need more than that are known here, so a
//! new check is only a new method, and a wrong name is found by the compiler, which also suggests
//! the right one.

use proc_macro2::{Span, TokenStream};
use quote::{ToTokens, quote, quote_spanned};
use syn::{
    Attribute, Error, Expr, Ident, Lit, LitStr, Member, Result, Token,
    ext::IdentExt,
    parenthesized,
    parse::{Parse, ParseStream},
    punctuated::Punctuated,
    token::{Comma, Paren},
};

/// Finds the other field that `matches(other)` names: its name in errors, and where it is.
pub type Siblings<'a> = &'a dyn Fn(&Member) -> Option<(String, TokenStream)>;

/// All `#[check(...)]` of one field, ready to be written.
pub struct Checks(Vec<List>);

/// What is between the parentheses of `#[check(...)]` or `each(...)`.
struct List {
    checks: Vec<Check>,
    message: Option<Expr>,
}

struct Check {
    name: Ident,
    form: Form,
}

enum Form {
    /// `email`, `len(2..=50)`
    Call(Punctuated<Expr, Comma>),
    Each(List),
    Matches(Member),
    OneOf(Punctuated<Expr, Comma>),
    Pattern(LitStr),
}

impl Checks {
    pub fn read(attributes: &[Attribute]) -> Result<Self> {
        let checks = attributes.iter().filter(|a| a.path().is_ident("check"));
        checks
            .map(|a| a.parse_args())
            .collect::<Result<_>>()
            .map(Self)
    }

    /// Whether anything inside is checked by its own `Validate`.
    pub fn nested(&self) -> bool {
        self.0.iter().any(List::nested)
    }

    /// One statement for each `#[check(...)]`, all beginning with `field`.
    pub fn write(&self, field: &TokenStream, siblings: Siblings) -> Result<TokenStream> {
        let calls = self
            .0
            .iter()
            .map(|list| list.write(siblings))
            .collect::<Result<Vec<_>>>()?;
        Ok(quote!(#(#field #calls;)*))
    }
}

impl List {
    fn nested(&self) -> bool {
        self.checks.iter().any(|check| match &check.form {
            Form::Each(list) => list.nested(),
            _ => check.name == "nested",
        })
    }

    fn write(&self, siblings: Siblings) -> Result<TokenStream> {
        let message = self.message.iter().map(|text| quote!(.message(#text)));
        let checks = self
            .checks
            .iter()
            .map(|c| c.write(siblings))
            .collect::<Result<Vec<_>>>()?;
        Ok(quote!(#(#message)* #(#checks)*))
    }
}

impl Check {
    fn write(&self, siblings: Siblings) -> Result<TokenStream> {
        let name = &self.name;
        let span = name.span();
        Ok(match &self.form {
            Form::Call(values) => quote_spanned!(span=> .#name(#values)),
            Form::OneOf(values) => quote_spanned!(span=> .#name(&[#values])),
            Form::Each(list) => {
                let item = Ident::new("item", Span::mixed_site());
                let checks = list.write(siblings)?;
                quote_spanned!(span=> .#name(|#item| { #item #checks; }))
            }
            Form::Matches(other) => {
                let (other_name, other) = siblings(other).ok_or_else(|| {
                    Error::new_spanned(other, "There is no field with this name.")
                })?;
                quote_spanned!(span=> .#name(#other_name, #other))
            }
            Form::Pattern(pattern) => {
                let whole = whole(pattern)?;
                quote_spanned! {span=> .#name({
                    static PATTERN: ::ax1s_validate::__private::LazyLock<
                        ::ax1s_validate::__private::Regex,
                    > = ::ax1s_validate::__private::LazyLock::new(
                        || ::ax1s_validate::__private::regex(#whole),
                    );
                    &PATTERN
                })}
            }
        })
    }
}

impl Parse for List {
    fn parse(input: ParseStream) -> Result<Self> {
        let mut list = Self {
            checks: Vec::new(),
            message: None,
        };
        if input.is_empty() {
            let text = "Say what to check, for example `#[check(email)]`.";
            return Err(Error::new(input.span(), text));
        }
        while !input.is_empty() {
            let name = input.call(Ident::parse_any)?;
            if input.peek(Token![=]) {
                if name != "message" {
                    let text = format!("Only `message` is written with `=`. Write `{name}(...)`.");
                    return Err(Error::new(name.span(), text));
                }
                input.parse::<Token![=]>()?;
                if list.message.replace(input.parse()?).is_some() {
                    return Err(Error::new(name.span(), "There is a message already."));
                }
            } else if name == "message" {
                return Err(Error::new(name.span(), "Write it as `message = \"...\"`."));
            } else {
                list.checks.push(Check {
                    form: form(&name, input)?,
                    name,
                });
            }
            if !input.is_empty() {
                input.parse::<Token![,]>()?;
            }
        }
        match (&list.message, list.checks.is_empty()) {
            (Some(message), true) => Err(Error::new_spanned(
                message,
                "This message has no check. It belongs in the same `#[check(...)]` as the check.",
            )),
            _ => Ok(list),
        }
    }
}

/// Reads the values of one check.
fn form(name: &Ident, input: ParseStream) -> Result<Form> {
    let text = name.to_string();
    let needs = |example: &str| Error::new(name.span(), format!("Write it as `{example}`."));
    if !input.peek(Paren) {
        return match text.as_str() {
            "len" => Err(needs("len(2..=50)")),
            "range" => Err(needs("range(1..=10)")),
            "each" => Err(needs("each(email)")),
            "with" => Err(needs("with(your_function)")),
            "one_of" => Err(needs("one_of(\"a\", \"b\")")),
            "matches" => Err(needs("matches(other_field)")),
            "pattern" => Err(needs("pattern(\"[a-z]+\")")),
            "starts_with" | "ends_with" | "contains" => Err(needs(&format!("{text}(\"...\")"))),
            _ => Ok(Form::Call(Punctuated::new())),
        };
    }
    let inside;
    parenthesized!(inside in input);
    let form = match text.as_str() {
        "each" => Form::Each(inside.parse()?),
        "matches" => Form::Matches(inside.parse()?),
        "pattern" => Form::Pattern(inside.parse()?),
        "one_of" => {
            let values = inside.parse_terminated(Expr::parse, Token![,])?;
            if let Some(value) = values.iter().find(|value| !maybe_text(value)) {
                return Err(Error::new_spanned(
                    value,
                    "`one_of` is for text: `one_of(\"a\", \"b\")`.",
                ));
            }
            if values.is_empty() {
                return Err(needs("one_of(\"a\", \"b\")"));
            }
            Form::OneOf(values)
        }
        _ => Form::Call(inside.parse_terminated(Expr::parse, Token![,])?),
    };
    match inside.is_empty() {
        true => Ok(form),
        false => Err(inside.error("This is too much here.")),
    }
}

/// Text, or something with a name that may be text.
fn maybe_text(value: &Expr) -> bool {
    !matches!(value, Expr::Lit(literal) if !matches!(literal.lit, Lit::Str(_)))
}

/// Makes the expression fit the whole text, and tries it now instead of when the program runs.
#[cfg(feature = "regex")]
fn whole(pattern: &LitStr) -> Result<impl ToTokens> {
    let whole = format!(r"\A(?:{})\z", pattern.value());
    for text in [pattern.value(), whole.clone()] {
        regex::Regex::new(&text).map_err(|error| Error::new(pattern.span(), error))?;
    }
    Ok(LitStr::new(&whole, pattern.span()))
}

#[cfg(not(feature = "regex"))]
fn whole(pattern: &LitStr) -> Result<impl ToTokens> {
    let text = "`pattern` needs the feature `regex`: cargo add ax1s-validate --features regex";
    Err::<LitStr, _>(Error::new(pattern.span(), text))
}
