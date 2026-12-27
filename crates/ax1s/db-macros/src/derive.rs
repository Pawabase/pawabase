//! Structs from rows, and rows from structs.

use proc_macro2::TokenStream;
use quote::quote;
use syn::{Data, DeriveInput, Error, Field, Fields, Ident, LitStr, Result, ext::IdentExt};

#[derive(Default)]
struct Column {
    name: String,
    json: bool,
    default: bool,
    skip: bool,
}

pub fn row(input: TokenStream) -> Result<TokenStream> {
    let input: DeriveInput = syn::parse2(input)?;
    let fields = columns(&input)?.into_iter().map(|(field, column)| {
        let name = &column.name;
        if column.skip {
            return quote!(#field: ::core::default::Default::default());
        }
        let read = match (column.default, column.json) {
            (false, false) => quote!(record.take(#name)?),
            (false, true) => quote!(record.take::<::ax1s_db::Json<_>>(#name)?.0),
            (true, false) => quote!(record.take_if_there(#name)?.unwrap_or_default()),
            (true, true) => {
                quote!(record.take_if_there::<::ax1s_db::Json<_>>(#name)?.map(|json| json.0).unwrap_or_default())
            }
        };
        quote!(#field: #read)
    });
    let name = &input.ident;
    let (impls, types, bounds) = input.generics.split_for_impl();
    Ok(quote! {
        impl #impls ::ax1s_db::Row for #name #types #bounds {
            fn from_record(record: &mut ::ax1s_db::Record) -> ::ax1s_db::Result<Self> {
                ::core::result::Result::Ok(Self { #(#fields),* })
            }
        }
    })
}

pub fn insert(input: TokenStream) -> Result<TokenStream> {
    let input: DeriveInput = syn::parse2(input)?;
    let columns: Vec<_> = columns(&input)?.into_iter().filter(|(_, c)| !c.skip).collect();
    let names = columns.iter().map(|(_, column)| &column.name);
    let values = columns.iter().map(|(field, column)| {
        if column.json {
            quote!(::ax1s_db::ToValue::to_value(&::ax1s_db::Json(&self.#field)))
        } else {
            quote!(::ax1s_db::ToValue::to_value(&self.#field))
        }
    });
    let name = &input.ident;
    let (impls, types, bounds) = input.generics.split_for_impl();
    Ok(quote! {
        impl #impls ::ax1s_db::Insert for #name #types #bounds {
            const COLUMNS: &'static [&'static str] = &[#(#names),*];

            fn values(&self) -> ::std::vec::Vec<::ax1s_db::Value> {
                ::std::vec![#(#values),*]
            }
        }
    })
}

fn columns(input: &DeriveInput) -> Result<Vec<(&Ident, Column)>> {
    let Data::Struct(data) = &input.data else {
        return Err(Error::new_spanned(&input.ident, "Only a struct can be a row."));
    };
    let Fields::Named(fields) = &data.fields else {
        return Err(Error::new_spanned(
            &input.ident,
            "The fields need names, because they are matched with columns. Tuples are rows already.",
        ));
    };
    fields
        .named
        .iter()
        .filter_map(|field| Some((field.ident.as_ref()?, column(field))))
        .map(|(name, column)| Ok((name, column?)))
        .collect()
}

fn column(field: &Field) -> Result<Column> {
    let name = field.ident.as_ref().map(|name| name.unraw().to_string()).unwrap_or_default();
    let mut column = Column { name, ..Column::default() };
    for attribute in field.attrs.iter().filter(|attribute| attribute.path().is_ident("col")) {
        attribute.parse_nested_meta(|meta| {
            if meta.path.is_ident("rename") {
                column.name = meta.value()?.parse::<LitStr>()?.value();
            } else if meta.path.is_ident("json") {
                column.json = true;
            } else if meta.path.is_ident("default") {
                column.default = true;
            } else if meta.path.is_ident("skip") {
                column.skip = true;
            } else {
                return Err(meta.error("This can be: rename = \"…\", json, default or skip."));
            }
            Ok(())
        })?;
    }
    Ok(column)
}
