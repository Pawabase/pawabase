//! Finds the route of a request.

use crate::{
    Error, IntoResponse, Next, Request, Response, Result, Status,
    chain::{Answering, Chain, Layer, calm},
    connection::Connection,
    context::{Context, Pattern},
    handler::Endpoint,
    routes::Routes,
    shared::{Shared, short},
};
use http::{HeaderValue, Method, header::ALLOW};
use smallvec::SmallVec;
use std::sync::Arc;

/// Marks an answer that has no end of its own.
#[derive(Clone)]
pub(crate) struct Endless;

/// The app as it runs. Nothing in it changes any more.
pub(crate) struct Router {
    /// One tree for each method, the ones asked for most first.
    trees: Vec<(Method, matchit::Router<Target>)>,
    /// What answers any method.
    any: matchit::Router<Target>,
    missing: Arc<Chain>,
    not_allowed: Arc<Chain>,
    shared: Arc<Shared>,
}

struct Target {
    pattern: Arc<Pattern>,
    chain: Arc<Chain>,
}

impl Router {
    pub fn new(
        routes: Routes,
        shared: Shared,
        fallback: Option<Arc<dyn Endpoint>>,
    ) -> Result<Self> {
        if let Some(name) = shared.twice {
            let name = short(name);
            return Err(Error::internal(format!(
                "`share` has two of type {name}. Wrap one in a struct of its own."
            )));
        }
        let around = |inner: Vec<Arc<dyn Layer>>, end| {
            let layers = routes.layers.iter().cloned().chain(inner).collect();
            Arc::new(Chain { layers, end })
        };
        let mut trees: Vec<(Method, matchit::Router<Target>)> = Vec::new();
        let mut any = matchit::Router::new();
        for route in routes.list {
            let method = route.method.as_ref().map_or("any method at", |method| method.as_str());
            let name = format!("{method} {}", route.path);
            if let Some(need) = route.needs.list.iter().find(|need| !shared.has(need.id)) {
                let hint = match need.guessed {
                    true => " Or derive `Input` for it, if it comes with the request.",
                    false => "",
                };
                return Err(Error::internal(format!(
                    "{name} needs a {}, and the app does not have one. Add it to `share`.{hint}",
                    short(need.name)
                )));
            }
            if route.needs.bodies > 1 {
                return Err(Error::internal(format!(
                    "Two arguments of {name} read the body, and it can be read once."
                )));
            }
            let names = names(&route.path);
            let target = Target {
                pattern: Arc::new(Pattern { text: route.path.clone(), names }),
                chain: around(route.layers, route.end),
            };
            let tree = match route.method {
                None => &mut any,
                Some(wanted) => match trees.iter().position(|(method, _)| *method == wanted) {
                    Some(i) => &mut trees[i].1,
                    None => {
                        trees.push((wanted, matchit::Router::new()));
                        let last = trees.len() - 1;
                        &mut trees[last].1
                    }
                },
            };
            tree.insert(route.path, target).map_err(|error| match error {
                matchit::InsertError::Conflict { with } => Error::internal(format!(
                    "{name} cannot be told apart from {with}, which is there already."
                )),
                error => Error::internal(format!("The path of {name} is not right: {error}.")),
            })?;
        }
        Ok(Self {
            trees,
            any,
            missing: around(vec![], fallback.unwrap_or_else(|| Arc::new(Missing))),
            not_allowed: around(vec![], Arc::new(NotAllowed)),
            shared: Arc::new(shared),
        })
    }

    pub async fn answer(&self, mut req: Request, connection: Arc<Connection>) -> Response {
        let stopping = connection.stopping.clone();
        let mut context = Context {
            shared: self.shared.clone(),
            connection,
            route: None,
            params: SmallVec::new(),
        };
        let chain = match self.find(&req) {
            Some(found) => {
                context.route = Some(found.value.pattern.clone());
                let start = req.uri().path().as_ptr() as usize;
                context.params = found
                    .params
                    .iter()
                    .map(|(_, value)| {
                        let from = value.as_ptr() as usize - start;
                        (from as u32, (from + value.len()) as u32)
                    })
                    .collect();
                found.value.chain.clone()
            }
            None => match self.allowed(req.uri().path()) {
                Some(allowed) => {
                    req.extensions_mut().insert(allowed);
                    self.not_allowed.clone()
                }
                None => self.missing.clone(),
            },
        };
        req.extensions_mut().insert(context);
        let mut answer = calm(Next::new(chain).run(req)).await;
        // Events could go on for ever, and would keep the app from stopping.
        if answer.extensions_mut().remove::<Endless>().is_some() {
            return answer.map(|body| body.until(async move { stopping.wait().await }));
        }
        answer
    }

    fn find<'a>(&'a self, req: &'a Request) -> Option<matchit::Match<'a, 'a, &'a Target>> {
        let path = req.uri().path();
        let of = |wanted: &Method| {
            let (_, tree) = self.trees.iter().find(|(method, _)| method == wanted)?;
            tree.at(path).ok()
        };
        of(req.method())
            .or_else(|| if req.method() == Method::HEAD { of(&Method::GET) } else { None })
            .or_else(|| self.any.at(path).ok())
    }

    /// The methods this path does have.
    fn allowed(&self, path: &str) -> Option<Allowed> {
        let mut methods: Vec<&str> = self
            .trees
            .iter()
            .filter(|(_, tree)| tree.at(path).is_ok())
            .map(|(method, _)| method.as_str())
            .collect();
        if methods.contains(&"GET") && !methods.contains(&"HEAD") {
            methods.push("HEAD");
        }
        (!methods.is_empty()).then(|| Allowed(methods.join(", ")))
    }
}

#[derive(Clone)]
struct Allowed(String);

struct NotAllowed;

impl Endpoint for NotAllowed {
    fn call(&self, req: Request) -> Answering<'_> {
        Box::pin(async move {
            let body = serde_json::json!({
                "error": "method_not_allowed",
                "message": format!("{} is not possible here.", req.method()),
            });
            let mut answer = (Status::METHOD_NOT_ALLOWED, crate::Json(body)).into_response();
            if let Some(Allowed(methods)) = req.extensions().get()
                && let Ok(methods) = HeaderValue::from_str(methods)
            {
                answer.headers_mut().insert(ALLOW, methods);
            }
            answer
        })
    }
}

struct Missing;

impl Endpoint for Missing {
    fn call(&self, _: Request) -> Answering<'_> {
        Box::pin(async { Error::not_found("There is nothing here.").into_response() })
    }
}

/// `["user", "path"]` of `/files/{user}/{*path}`.
fn names(path: &str) -> Vec<String> {
    let plain = path.replace("{{", "").replace("}}", "");
    plain
        .split('{')
        .skip(1)
        .filter_map(|part| Some(part.split_once('}')?.0.trim_start_matches('*').to_owned()))
        .collect()
}
