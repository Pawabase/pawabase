//! Writes `impl Validate`.

use crate::{
    checks::Checks,
    names::{Case, Serde},
};
use proc_macro2::{Span, TokenStream, TokenTree};
use quote::{ToTokens, format_ident, quote};
use syn::{
    Data, DeriveInput, Error, Fields, Ident, Index, Member, Result, ext::IdentExt, parse_quote,
};

/// One field: what it is called in Rust and in errors, where it is, and what to check.
struct Field<'a> {
    member: Member,
    /// `None` when it has no name of its own in what was sent.
    name: Option<String>,
    place: TokenStream,
    checks: Checks,
    ty: &'a syn::Type,
}

pub fn expand(input: &DeriveInput) -> Result<TokenStream> {
    let serde = Serde::read(&input.attrs)?;
    let c = Ident::new("c", Span::mixed_site());
    let mut nested = Vec::new();

    let body = match &input.data {
        Data::Struct(data) => {
            let fields = fields(
                &data.fields,
                serde.rename_all,
                serde.transparent,
                |member| quote!(&self.#member),
            )?;
            nested.extend(fields.iter().filter(|f| f.checks.nested()).map(|f| f.ty));
            write_fields(&fields, &c)?
        }
        Data::Enum(data) => {
            let mut arms = Vec::new();
            for variant in &data.variants {
                let own = Serde::read(&variant.attrs)?;
                let case = own.rename_all.or(serde.rename_all_fields);
                let fields = fields(&variant.fields, case, false, |member| {
                    format_ident!("field_{}", member, span = Span::mixed_site()).into_token_stream()
                })?;
                let checks = write_fields(&fields, &c)?;
                if checks.is_empty() {
                    continue;
                }
                nested.extend(fields.iter().filter(|f| f.checks.nested()).map(|f| f.ty));
                let ident = &variant.ident;
                let (members, places): (Vec<_>, Vec<_>) =
                    fields.iter().map(|f| (&f.member, &f.place)).unzip();
                let checks = match variant_name(&serde, own, ident) {
                    Some(name) => quote!(#c.at(#name, |#c| { #checks });),
                    None => checks,
                };
                arms.push(quote!(Self::#ident { #(#members: #places),* } => { #checks }));
            }
            quote!(match self { #(#arms)* _ => {} })
        }
        Data::Union(data) => {
            return Err(Error::new(
                data.union_token.span,
                "A union cannot be checked.",
            ));
        }
    };

    let whole = Checks::read(&input.attrs)?.write(&quote!(#c.value(self)), &|_| None)?;
    let mut generics = input.generics.clone();
    let params: Vec<Ident> = generics
        .type_params()
        .map(|param| param.ident.clone())
        .collect();
    let used = params
        .iter()
        .filter(|param| nested.iter().any(|ty| mentions(ty, param)));
    let bounds = used.map(|param| parse_quote!(#param: ::ax1s_validate::Validate));
    let bounds: Vec<syn::WherePredicate> = bounds.collect();
    generics.make_where_clause().predicates.extend(bounds);

    let ident = &input.ident;
    let (impl_generics, type_generics, conditions) = generics.split_for_impl();
    Ok(quote! {
        #[automatically_derived]
        impl #impl_generics ::ax1s_validate::Validate for #ident #type_generics #conditions {
            #[allow(unused_variables, unreachable_patterns, clippy::all)]
            fn check(&self, #c: &mut ::ax1s_validate::Checker) {
                #body
                #whole
            }
        }
    })
}

fn fields<'a>(
    fields: &'a Fields,
    case: Option<Case>,
    transparent: bool,
    place: impl Fn(&Member) -> TokenStream,
) -> Result<Vec<Field<'a>>> {
    let alone = matches!(fields, Fields::Unnamed(fields) if fields.unnamed.len() == 1);
    let read = |(index, field): (usize, &'a syn::Field)| {
        let serde = Serde::read(&field.attrs)?;
        let member = match &field.ident {
            Some(ident) => Member::Named(ident.clone()),
            None => Member::Unnamed(Index::from(index)),
        };
        let name = match &field.ident {
            _ if alone || transparent || serde.flatten => None,
            Some(ident) => serde.rename.or_else(|| {
                let name = ident.unraw().to_string();
                Some(case.map_or(name.clone(), |case| case.field(&name)))
            }),
            None => Some(index.to_string()),
        };
        let checks = Checks::read(&field.attrs)?;
        Ok(Field {
            place: place(&member),
            member,
            name,
            checks,
            ty: &field.ty,
        })
    };
    fields.iter().enumerate().map(read).collect()
}

fn write_fields(fields: &[Field], c: &Ident) -> Result<TokenStream> {
    let siblings = |wanted: &Member| {
        let other = fields.iter().find(|field| field.member == *wanted)?;
        let name = other.name.clone().unwrap_or_else(|| "value".into());
        Some((name, other.place.clone()))
    };
    let mut all = TokenStream::new();
    for Field {
        name,
        place,
        checks,
        ..
    } in fields
    {
        let start = match name {
            Some(name) => quote!(#c.field(#name, #place)),
            None => quote!(#c.value(#place)),
        };
        all.extend(checks.write(&start, &siblings)?);
    }
    Ok(all)
}

/// What stands in front of the fields of a variant, by how serde tells variants apart.
fn variant_name(container: &Serde, own: Serde, ident: &Ident) -> Option<String> {
    if container.content.is_some() {
        return container.content.clone();
    }
    if container.untagged || container.tag || own.untagged {
        return None;
    }
    let name = ident.unraw().to_string();
    own.rename.or_else(|| {
        Some(
            container
                .rename_all
                .map_or(name.clone(), |c| c.variant(&name)),
        )
    })
}

/// Whether the type parameter is somewhere in this type.
fn mentions(ty: &syn::Type, param: &Ident) -> bool {
    fn look(tokens: TokenStream, param: &Ident) -> bool {
        tokens.into_iter().any(|token| match token {
            TokenTree::Ident(ident) => ident == *param,
            TokenTree::Group(group) => look(group.stream(), param),
            _ => false,
        })
    }
    look(ty.to_token_stream(), param)
}
