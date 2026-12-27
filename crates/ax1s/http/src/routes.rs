//! Routes, which can be put together from parts.

use crate::{
    Handler, Middleware, Next, Request, Response,
    chain::{Answering, Layer},
    handler::{Endpoint, Known},
    shared::Needs,
};
use ax1s_core::IntoSize;
use http::Method;
use std::{marker::PhantomData, sync::Arc};

/// Some routes, for a file of their own. [`routes!`](crate::routes) makes them.
///
/// ```
/// use ax1s_http::{Axis, Routes, get, options, routes};
/// # async fn admins_only(req: ax1s_http::Request, next: ax1s_http::Next) -> ax1s_http::Response { next.run(req).await }
///
/// #[get("/")]
/// async fn list() -> &'static str { "all users" }
///
/// #[get("/{id}")]
/// async fn show(id: u64) -> String { format!("user {id}") }
///
/// pub fn users() -> Routes {
///     routes![list, show].wrap(admins_only)
/// }
///
/// let app = Axis::new(options! {
///     groups: { "/users": users() },
/// });
/// ```
#[derive(Clone, Default)]
#[must_use]
pub struct Routes {
    pub(crate) list: Vec<Route>,
    pub(crate) layers: Vec<Arc<dyn Layer>>,
}

#[derive(Clone)]
pub(crate) struct Route {
    /// `None` is any.
    pub method: Option<Method>,
    pub path: String,
    pub end: Arc<dyn Endpoint>,
    pub needs: Needs,
    pub layers: Vec<Arc<dyn Layer>>,
}

/// A function with `#[get(…)]`, or one of its sisters, above it.
#[diagnostic::on_unimplemented(
    message = "`{Self}` is not a route",
    note = "write `#[get(\"/path\")]` above the function, or give `get(\"/path\", function)`"
)]
pub trait Routed {
    /// The route.
    fn routes() -> Routes;
}

impl Routes {
    /// No routes yet.
    pub fn new() -> Self {
        Self::default()
    }

    /// Adds other routes. What wraps them goes along, and wraps only them.
    pub fn and(self, routes: Routes) -> Self {
        self.at("", routes)
    }

    /// Adds other routes under a path.
    pub fn at(mut self, path: &str, routes: Routes) -> Self {
        for mut route in routes.list {
            route.path = joined(path, &route.path);
            route.layers.splice(0..0, routes.layers.iter().cloned());
            self.list.push(route);
        }
        self
    }

    /// Wraps every route here, wherever this stands among them. The first is the outermost.
    pub fn wrap(mut self, middleware: impl Middleware) -> Self {
        self.layers.push(Arc::new(middleware));
        self
    }

    /// Lets these routes take bodies of this size, whatever `max_body` of the app says.
    ///
    /// ```
    /// use ax1s_http::{post, routes};
    ///
    /// let files = routes![post("/files", async |file: String| file)].max_body("50mb");
    /// ```
    pub fn max_body(self, size: impl IntoSize) -> Self {
        let size = size.into_size();
        self.wrap(move |req: Request, next: Next| next.run(req.map(|body| body.limit(size))))
    }
}

macro_rules! functions {
    ($($name:ident $method:ident;)*) => {$(
        #[doc = concat!("Answers `", stringify!($method), "`. Above a function as `#[", stringify!($name), "(…)]`, or for a short one:")]
        ///
        /// ```
        #[doc = concat!("use ax1s_http::{", stringify!($name), ", routes};")]
        ///
        #[doc = concat!("let routes = routes![", stringify!($name), "(\"/health\", async || \"fine\")];")]
        /// ```
        pub fn $name<A: 'static>(path: &str, handler: impl Handler<A>) -> Routes {
            route(Method::$method, path, handler)
        }
    )*};
}

functions! {
    get GET;
    post POST;
    put PUT;
    patch PATCH;
    delete DELETE;
    head HEAD;
}

/// Answers any method you name. Above a function it is `#[route(OPTIONS, "/")]`.
pub fn route<A: 'static, H: Handler<A>>(method: Method, path: &str, handler: H) -> Routes {
    let mut needs = Needs::of(&method);
    H::needs(&mut needs);
    single(Some(method), path, needs, Arc::new(Known(handler, PhantomData)))
}

/// Answers every method that has no route of its own on this path. Above a function it is
/// `#[any("/")]`; take a `Method` to know which it was.
///
/// ```
/// use ax1s_http::{Method, any, routes};
///
/// let routes = routes![any("/echo", async |method: Method| method.to_string())];
/// ```
pub fn any<A: 'static, H: Handler<A>>(path: &str, handler: H) -> Routes {
    let mut needs = Needs::of(&Method::POST);
    H::needs(&mut needs);
    single(None, path, needs, Arc::new(Known(handler, PhantomData)))
}

/// What the macros make of a function.
#[doc(hidden)]
pub fn made<F, Later>(method: Option<Method>, path: &str, needs: Needs, answer: F) -> Routes
where
    F: Fn(Request) -> Later + Send + Sync + 'static,
    Later: Future<Output = Response> + Send + 'static,
{
    single(method, path, needs, Arc::new(Made(answer)))
}

struct Made<F>(F);

impl<F, Later> Endpoint for Made<F>
where
    F: Fn(Request) -> Later + Send + Sync,
    Later: Future<Output = Response> + Send + 'static,
{
    fn call(&self, req: Request) -> Answering<'_> {
        Box::pin(self.0(req))
    }
}

fn single(method: Option<Method>, path: &str, needs: Needs, end: Arc<dyn Endpoint>) -> Routes {
    let route = Route { method, path: joined("", path), end, needs, layers: Vec::new() };
    Routes { list: vec![route], layers: Vec::new() }
}

/// `/users` and `/` make `/users`.
fn joined(prefix: &str, path: &str) -> String {
    let mut whole = String::from("/");
    whole.push_str(prefix.trim_matches('/'));
    let path = path.strip_prefix('/').unwrap_or(path);
    if !path.is_empty() {
        if whole.len() > 1 {
            whole.push('/');
        }
        whole.push_str(path);
    }
    whole
}
