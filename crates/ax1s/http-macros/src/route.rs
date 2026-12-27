//! `#[get("/users/{id}")]` above a function.

use proc_macro2::{Span, TokenStream};
use quote::{format_ident, quote, quote_spanned};
use syn::{
    Error, Expr, FnArg, Ident, ItemFn, LitInt, LitStr, Pat, Result, Token, Type,
    ext::IdentExt,
    parse::{Parse, ParseStream, Parser},
    parse2,
    spanned::Spanned,
};

/// What stands in the attribute.
pub struct Written {
    /// `None` is any.
    method: Option<Ident>,
    path: LitStr,
    status: Option<LitInt>,
    socket: Option<Socket>,
}

/// What `#[ws(…)]` can also say.
#[derive(Default)]
struct Socket {
    origins: Option<Expr>,
    max_message: Option<Expr>,
}

/// `#[route(GET, "/")]`
impl Parse for Written {
    fn parse(input: ParseStream) -> Result<Self> {
        let method: Ident = input.parse()?;
        input.parse::<Token![,]>()?;
        rest(Some(method), input)
    }
}

/// `#[get("/")]`
pub fn with_method(method: &str, arguments: TokenStream) -> Result<Written> {
    let method = Ident::new(method, Span::call_site());
    (|input: ParseStream| rest(Some(method.clone()), input)).parse2(arguments)
}

/// `#[any("/")]`
pub fn with_any(arguments: TokenStream) -> Result<Written> {
    (|input: ParseStream| rest(None, input)).parse2(arguments)
}

/// `#[ws("/")]`
pub fn with_socket(arguments: TokenStream) -> Result<Written> {
    let read = |input: ParseStream| {
        let path = path(input)?;
        let mut socket = Socket::default();
        while !input.is_empty() {
            input.parse::<Token![,]>()?;
            if input.is_empty() {
                break;
            }
            let name: Ident = input.parse()?;
            input.parse::<Token![=]>()?;
            let value = Some(input.parse()?);
            match name.to_string().as_str() {
                "origins" => socket.origins = value,
                "max_message" => socket.max_message = value,
                _ => {
                    let text = "Only `origins = [\"https://…\"]` and `max_message = \"1mb\"` can stand here.";
                    return Err(Error::new(name.span(), text));
                }
            }
        }
        let method = Ident::new("GET", Span::call_site());
        Ok(Written { method: Some(method), path, status: None, socket: Some(socket) })
    };
    read.parse2(arguments)
}

fn path(input: ParseStream) -> Result<LitStr> {
    if !input.peek(LitStr) {
        return Err(input.error("Say which path: `\"/users/{id}\"`."));
    }
    let path: LitStr = input.parse()?;
    if !path.value().starts_with('/') {
        return Err(Error::new(path.span(), "A path starts with `/`."));
    }
    Ok(path)
}

fn rest(method: Option<Ident>, input: ParseStream) -> Result<Written> {
    let path = path(input)?;
    let mut status = None;
    while !input.is_empty() {
        input.parse::<Token![,]>()?;
        if input.is_empty() {
            break;
        }
        let name: Ident = input.parse()?;
        if name != "status" {
            return Err(Error::new(name.span(), "Only `status = 201` can stand here."));
        }
        input.parse::<Token![=]>()?;
        let code: LitInt = input.parse()?;
        if !(200..300).contains(&code.base10_parse::<u16>()?) {
            let text = "This is the status when it goes well, so it is between 200 and 299.";
            return Err(Error::new(code.span(), text));
        }
        status = Some(code);
    }
    Ok(Written { method, path, status, socket: None })
}

/// One argument, as the caller of the function sees it.
struct Argument<'a> {
    name: String,
    ty: &'a Type,
}

pub fn expand(written: Written, function: TokenStream) -> Result<TokenStream> {
    let function: ItemFn = parse2(function)?;
    let Written { method, path, status, socket } = written;
    let arguments = arguments(&function)?;
    let names = names(&path.value());
    all_are_taken(&names, &arguments, &path)?;

    let ItemFn { vis, sig, .. } = &function;
    let ident = &sig.ident;
    let cfg: Vec<_> = function.attrs.iter().filter(|a| a.path().is_ident("cfg")).collect();

    let private = quote!(::ax1s_http::__private);
    let [asked, needs, value, answer] =
        ["asked", "needs", "value", "answer"].map(|name| Ident::new(name, Span::mixed_site()));
    let locals: Vec<Ident> = (0..arguments.len())
        .map(|i| format_ident!("argument_{}", i, span = Span::mixed_site()))
        .collect();

    let last = arguments.len().saturating_sub(1);
    let (mut reads, mut asks) = (TokenStream::new(), TokenStream::new());
    let takes_socket = |ty: &Type| matches!(ty, Type::Path(ty) if ty.path.segments.last().is_some_and(|last| last.ident == "Socket"));
    let mut the_socket = None;
    for (i, (Argument { name, ty }, local)) in arguments.iter().zip(&locals).enumerate() {
        if socket.is_some() && takes_socket(ty) {
            the_socket = Some(local);
            continue;
        }
        let span = ty.span();
        let is_last = i == last;
        let pick = match names.contains(name) {
            true => quote_spanned!(span=> (&&#private::InPath::<#ty>::new())),
            false => quote_spanned!(span=> (&&&&&#private::Pick::<#ty>::new())),
        };
        asks.extend(quote_spanned!(span=> #pick.needs(&mut #needs, #name);));
        reads.extend(quote_spanned! {span=>
            let #local: #ty = match #pick.read(&mut #asked, #name, #is_last).await {
                ::core::result::Result::Ok(value) => value,
                ::core::result::Result::Err(error) => {
                    return ::ax1s_http::IntoResponse::into_response(error);
                }
            };
        });
    }

    let some = quote!(::core::option::Option::Some);
    let (method, body) = match &method {
        Some(method) => {
            (quote!(#some(::ax1s_http::Method::#method)), quote!(::ax1s_http::Method::#method))
        }
        None => (quote!(::core::option::Option::None), quote!(::ax1s_http::Method::POST)),
    };
    let wait = sig.asyncness.map(|_| quote!(.await));
    let output = match &sig.output {
        syn::ReturnType::Type(_, ty) => ty.span(),
        syn::ReturnType::Default => ident.span(),
    };
    let shape = quote_spanned!(output=> (&&&&&&&#private::Shape::of(&#value)).answer(#value));
    let status = status.map(|code| quote!(let #answer = #private::with_status(#answer, #code);));
    let run = match &socket {
        None => quote! {
            #reads
            let #value = #ident(#(#locals),*)#wait;
            let #answer = #shape;
            #status
            #answer
        },
        Some(Socket { origins, max_message }) => {
            let Some(the_socket) = the_socket else {
                let text = "This needs an argument `mut socket: Socket`.";
                return Err(Error::new(ident.span(), text));
            };
            let live = quote!(::ax1s_realtime::__private);
            let opening = Ident::new("opening", Span::mixed_site());
            let origins = origins.iter();
            let most = max_message.iter();
            quote! {
                let #opening = #live::Opening::ask(&mut #asked).await;
                let #opening = #opening.and_then(|opening| opening #(.from(&#origins))*.check());
                let #opening = match #opening {
                    ::core::result::Result::Ok(opening) => opening #(.max_message(#most))*,
                    ::core::result::Result::Err(error) => {
                        return ::ax1s_http::IntoResponse::into_response(error);
                    }
                };
                #reads
                #opening.start(move |#the_socket: ::ax1s_realtime::Socket| async move {
                    #live::Ending::end(#ident(#(#locals),*)#wait)
                })
            }
        }
    };

    Ok(quote! {
        #function

        #(#cfg)*
        #[doc(hidden)]
        #[allow(non_camel_case_types, dead_code)]
        #vis struct #ident {}

        #(#cfg)*
        impl ::ax1s_http::Routed for #ident {
            #[allow(unused_imports, unused_mut, unused_variables, clippy::all)]
            fn routes() -> ::ax1s_http::Routes {
                use #private::{
                    AnyInPath as _, ByInput as _, ByParts as _, ByRequest as _, ByShare as _,
                    ByText as _, Empty as _, Maybe as _, MaybeReady as _, Ready as _,
                    TextInPath as _, Tried as _, Values as _, WithStatus as _,
                };
                let mut #needs = ::ax1s_http::Needs::of(&#body);
                #asks
                #private::made(#method, #path, #needs, |req: ::ax1s_http::Request| {
                    async move {
                        let mut #asked = #private::Asked::new(req);
                        #run
                    }
                })
            }
        }
    })
}

fn arguments(function: &ItemFn) -> Result<Vec<Argument<'_>>> {
    let generics = &function.sig.generics;
    if !generics.params.is_empty() {
        return Err(Error::new_spanned(generics, "A route cannot be generic."));
    }
    function.sig.inputs.iter().map(read).collect()
}

fn read(argument: &FnArg) -> Result<Argument<'_>> {
    match argument {
        FnArg::Receiver(this) => {
            Err(Error::new_spanned(this, "A route is a function of its own, without `self`."))
        }
        FnArg::Typed(argument) => {
            if let Type::Reference(ty) = &*argument.ty {
                let inner = &ty.elem;
                let text = match quote!(#inner).to_string().as_str() {
                    "str" => "Take it as `String`.".into(),
                    inner => format!("Take it by value: `{inner}`."),
                };
                return Err(Error::new_spanned(ty, text));
            }
            let name = match &*argument.pat {
                Pat::Ident(name) => name.ident.unraw().to_string(),
                _ => String::new(),
            };
            // `_id` is `{id}`, which is there and not needed.
            let name = name.trim_start_matches('_').to_owned();
            Ok(Argument { name, ty: &argument.ty })
        }
    }
}

/// `["user", "path"]` of `/files/{user}/{*path}`.
fn names(path: &str) -> Vec<String> {
    let plain = path.replace("{{", "").replace("}}", "");
    let parts = plain.split('{').skip(1);
    parts
        .filter_map(|part| Some(part.split_once('}')?.0.trim_start_matches('*').to_owned()))
        .collect()
}

/// A name in the path without an argument is nearly always a slip of the pen.
fn all_are_taken(names: &[String], arguments: &[Argument], path: &LitStr) -> Result<()> {
    let reads_all =
        arguments.iter().any(|argument| match argument.ty {
            Type::Path(ty) => ty.path.segments.last().is_some_and(|last| {
                ["Path", "Request", "Uri"].iter().any(|name| last.ident == name)
            }),
            _ => false,
        });
    let missing = names.iter().find(|name| !arguments.iter().any(|a| a.name == **name));
    match missing {
        Some(name) if !reads_all => Err(Error::new(
            path.span(),
            format!("`{{{name}}}` is in the path, and no argument is called `{name}`."),
        )),
        _ => Ok(()),
    }
}
