//! `routes![list, show, get("/", home)]`

use proc_macro2::TokenStream;
use quote::quote;
use syn::{
    Expr, Result, Token,
    parse::{Parse, ParseStream},
    punctuated::Punctuated,
};

pub struct List(Punctuated<Expr, Token![,]>);

impl Parse for List {
    fn parse(input: ParseStream) -> Result<Self> {
        Punctuated::parse_terminated(input).map(Self)
    }
}

impl From<Punctuated<Expr, Token![,]>> for List {
    fn from(list: Punctuated<Expr, Token![,]>) -> Self {
        Self(list)
    }
}

impl List {
    /// A name is a function with `#[get(…)]` above it. Anything else is `Routes` already.
    pub fn write(&self) -> TokenStream {
        let routes = self.0.iter().map(|route| match route {
            Expr::Path(function) => quote!(<#function as ::ax1s_http::Routed>::routes()),
            other => quote!(#other),
        });
        quote!(::ax1s_http::Routes::new()#(.and(#routes))*)
    }
}
