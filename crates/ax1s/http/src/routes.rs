//! Routes, which can be put together from parts.

use crate::{
    Handler, Middleware,
    chain::Layer,
    handler::{Endpoint, Known},
    shared::Needs,
};
use http::Method;
use std::{marker::PhantomData, sync::Arc};

/// A part of an app, for a file of its own. Put it in the app with [`App::at`](crate::App::at).
///
/// ```
/// use ax1s_http::{App, Routes};
/// # async fn list() {} async fn show() {}
/// # async fn admins_only(req: ax1s_http::Request, next: ax1s_http::Next) -> ax1s_http::Response { next.run(req).await }
///
/// fn users() -> Routes {
///     Routes::new().get("/", list).get("/{id}", show).wrap(admins_only)
/// }
///
/// let app = App::new().at("/users", users());
/// ```
#[derive(Default)]
#[must_use]
pub struct Routes {
    pub(crate) list: Vec<Route>,
    pub(crate) layers: Vec<Arc<dyn Layer>>,
}

pub(crate) struct Route {
    pub method: Method,
    pub path: String,
    pub end: Arc<dyn Endpoint>,
    pub needs: Needs,
    pub layers: Vec<Arc<dyn Layer>>,
}

macro_rules! methods {
    ($($name:ident $method:ident;)*) => {$(
        #[doc = concat!("Answers `", stringify!($method), "`.")]
        pub fn $name<A: 'static>(self, path: &str, handler: impl Handler<A>) -> Self {
            self.route(http::Method::$method, path, handler)
        }
    )*};
}
pub(crate) use methods;

impl Routes {
    /// No routes yet.
    pub fn new() -> Self {
        Self::default()
    }

    methods! {
        get GET;
        post POST;
        put PUT;
        patch PATCH;
        delete DELETE;
        head HEAD;
        options OPTIONS;
    }

    /// Answers any method you name.
    pub fn route<A: 'static, H: Handler<A>>(
        mut self,
        method: Method,
        path: &str,
        handler: H,
    ) -> Self {
        let mut needs = Needs::default();
        H::needs(&mut needs);
        self.list.push(Route {
            method,
            path: joined("", path),
            end: Arc::new(Known(handler, PhantomData)),
            needs,
            layers: Vec::new(),
        });
        self
    }

    /// Puts other routes under a path.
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
