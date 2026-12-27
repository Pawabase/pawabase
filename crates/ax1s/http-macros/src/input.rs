//! `#[derive(Input)]`: reads a struct from a request, and checks it.

use proc_macro2::TokenStream;
use quote::{format_ident, quote};
use syn::{Attribute, Data, DeriveInput, Error, Fields, Result};

pub fn expand(input: &DeriveInput) -> Result<TokenStream> {
    if !input.generics.params.is_empty() {
        return Err(Error::new_spanned(&input.generics, "An `Input` cannot be generic."));
    }
    let ident = &input.ident;
    let name = ident.to_string();
    let private = quote!(::ax1s_http::__private);

    // serde writes the reading for a twin of the struct, so nobody has to add serde themselves.
    let mut twin = input.clone();
    twin.ident = format_ident!("__{}", ident);
    twin.vis = syn::Visibility::Inherited;
    only_serde(&mut twin.attrs);
    match &mut twin.data {
        Data::Struct(data) => data.fields.iter_mut().for_each(|field| only_serde(&mut field.attrs)),
        Data::Enum(data) => {
            for variant in &mut data.variants {
                only_serde(&mut variant.attrs);
                variant.fields.iter_mut().for_each(|field| only_serde(&mut field.attrs));
            }
        }
        Data::Union(data) => {
            return Err(Error::new_spanned(data.union_token, "A union cannot be an `Input`."));
        }
    }
    let twin_ident = &twin.ident;
    let serde = format!("{private}::serde").replace(' ', "");

    let kind = match is_one_value(&input.data) {
        true => quote! {
            impl ::ax1s_http::Simple for #ident {
                fn check(&self) -> ::ax1s_http::Result {
                    #private::validate::Validate::validate(self)
                }
            }
        },
        false => quote!(impl ::ax1s_http::Input for #ident {}),
    };

    Ok(quote! {
        #[doc(hidden)]
        const _: () = {
            #[derive(#private::serde::Deserialize)]
            #[serde(crate = #serde, remote = #name)]
            #[allow(dead_code, non_camel_case_types)]
            #twin

            #[automatically_derived]
            impl<'de> #private::serde::Deserialize<'de> for #ident {
                fn deserialize<D: #private::serde::Deserializer<'de>>(
                    from: D,
                ) -> ::core::result::Result<Self, D::Error> {
                    #twin_ident::deserialize(from)
                }
            }

            #[automatically_derived]
            #kind
        };
        #private::validate::__validate_in_http! { #input }
    })
}

fn only_serde(attributes: &mut Vec<Attribute>) {
    attributes.retain(|attribute| attribute.path().is_ident("serde"));
}

/// `struct UserId(i64)` and `enum Sort { Newest, Oldest }` are one value, such as `?sort=Newest`.
fn is_one_value(data: &Data) -> bool {
    match data {
        Data::Struct(data) => matches!(&data.fields, Fields::Unnamed(f) if f.unnamed.len() == 1),
        Data::Enum(data) => data.variants.iter().all(|v| matches!(v.fields, Fields::Unit)),
        Data::Union(_) => false,
    }
}
