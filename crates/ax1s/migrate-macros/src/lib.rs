//! The macro of ax1s-migrate. Use that package instead of this one.

mod files;

use proc_macro::TokenStream;
use proc_macro2::Span;
use quote::quote;
use std::path::PathBuf;
use syn::{Error, LitStr, parse_macro_input};

/// Builds the files of a folder into your program. See `ax1s_migrate::migrations!`.
#[proc_macro]
pub fn migrations(input: TokenStream) -> TokenStream {
    let folder = parse_macro_input!(input as LitStr);
    let result = expand(&folder.value()).map_err(|problem| Error::new(folder.span(), problem));
    result.unwrap_or_else(Error::into_compile_error).into()
}

fn expand(folder: &str) -> Result<proc_macro2::TokenStream, String> {
    let root = std::env::var_os("CARGO_MANIFEST_DIR").ok_or("This works only with Cargo.")?;
    let folder = PathBuf::from(root).join(folder);
    let names = files::read(&folder)?;
    let text = |path: PathBuf| {
        let path = path
            .to_str()
            .ok_or("The path of this folder is not plain text.")?;
        Ok::<_, String>(LitStr::new(path, Span::call_site()))
    };
    let paths = names
        .iter()
        .map(|name| text(folder.join(name)))
        .collect::<Result<Vec<_>, _>>()?;
    let folder = text(folder)?;
    // `include_str!` also makes Cargo build again when a file changes.
    Ok(quote! {
        ::ax1s_migrate::Migrations::built_in(
            #folder,
            &[#((#names, ::core::include_str!(#paths))),*],
        )
    })
}
