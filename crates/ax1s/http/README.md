# ax1s-http

A small, fast HTTP server. Say what you need as arguments, and return what you have.

```sh
cargo add ax1s-http
cargo add tokio --features macros,rt-multi-thread
```

```rust,no_run
use ax1s_http::{Axis, Result, get, options};

#[get("/hello/{name}")]
async fn hello(name: String) -> String {
    format!("Hello, {name}")
}

#[tokio::main]
async fn main() -> Result {
    Axis::new(options! { routes: [hello] }).listen("127.0.0.1:3000").await
}
```

It runs on [hyper](https://hyper.rs) and speaks HTTP/1.1 and HTTP/2. `Request` and `Response` are those of the `http` crate.

## Arguments

What an argument is decides where it comes from:

| Argument | Comes from |
| --- | --- |
| its name is in the path: `id` for `/users/{id}` | that part of the path |
| a number, text, `bool`, `Id`, an IP address | after the `?`; `Option` may be missing, `Vec` may be there more than once |
| a struct with `#[derive(Input)]` | the body as JSON, or after the `?` for `GET`, `HEAD` and `DELETE` |
| `HeaderMap`, `Method`, `Uri`, `Peer`, `Request` | the request |
| `Body`, `Bytes`, `Json<T>`, `Form<T>` | the body: a stream, bytes, any JSON, a form |
| `Stopping`, `Option<Upgrade>` | the connection: when the app stops, and taking it over |
| `Given<T>` | what a middleware gave with `req.give(…)` |
| anything else, such as a database | what the app shares |

```rust
use ax1s_http::{Input, get, post};

#[derive(Input)]
struct NewUser {
    #[check(len(2..=50))]
    name: String,
    #[check(email)]
    email: String,
}

#[post("/users", status = 201)]
async fn create(new: NewUser) -> String {
    format!("{} <{}>", new.name, new.email)
}

#[get("/users")] // /users?page=2
async fn list(page: Option<u32>) -> String {
    format!("page {}", page.unwrap_or(1))
}
```

`Input` reads and checks: everything that is wrong is answered at once, before your code runs. The checks are those of `ax1s-validate`, and `#[serde(…)]` works as always. On `struct UserId(i64)`, or on an enum of names, it makes one value that can stand in an address.

`#[any("/path")]` answers every method that has no route of its own there.

For arguments of your own, implement `FromParts` or `FromRequest`.

## Answers

Return what you have:

| | Answer |
| --- | --- |
| text | text |
| a struct, a list, or anything else with `Serialize` | JSON |
| nothing | 204 |
| `None` | 404 |
| `Err(error)` | the status of its kind |
| `(Status::ACCEPTED, user)` | with that status |
| `Html`, `Redirect`, `Sse`, `Status`, `Body::stream(…)`, `Response` | what they say |

What caused an internal error goes to the log and never to the person who asked.

## Cookies

```rust
use ax1s_http::{Cookie, Cookies, get, post};

#[post("/theme/{name}")]
async fn choose(name: String) -> (Cookie, &'static str) {
    (Cookie::new("theme", name).last("365d"), "Saved")
}

#[get("/theme")]
async fn theme(cookies: Cookies) -> String {
    cookies.get("theme").unwrap_or("light".into()).into()
}
```

Scripts cannot read them, they need HTTPS, and other sites cannot send them along with what they post, unless you say otherwise.

## Options

```rust
use ax1s_http::{Axis, Request, RequestExt, Response, Next, Status, get, options, routes};

#[derive(Clone)]
struct Greeting(&'static str);

#[get("/")]
async fn home(greeting: Greeting) -> &'static str {
    greeting.0
}

#[get("/secret")]
async fn secret() -> &'static str {
    "Only for admins."
}

async fn admins_only(req: Request, next: Next) -> Result<Response, Status> {
    match req.header("x-key") {
        Some("open") => Ok(next.run(req).await),
        _ => Err(Status::FORBIDDEN),
    }
}

let app = Axis::new(options! {
    routes: [home, get("/health", async || "fine")],
    groups: { "/admin": routes![secret].wrap(admins_only) },
    share: [Greeting("Hello")],
    fallback: async || (Status::NOT_FOUND, "Nothing here"),
    max_body: "5mb",
    drain: "30s",
});
```

| | | Without it |
| --- | --- | --- |
| `routes` | functions with `#[get(…)]` above them, or `get("/path", …)` for a short one | |
| `groups` | routes under a path | |
| `share` | what routes can have as an argument, one of each type | |
| `wrap` | what goes around everything, the outermost first | |
| `fallback` | answers what no route does | 404 |
| `max_body` | the largest body it takes | 2 MB |
| `max_connections` | more have to wait | 50,000 |
| `drain` | how long open requests may take when it stops | 30 s |

A route that takes files can have more than `max_body`: read them with `body.limit("5gb")`, a piece at a time. `routes![…].max_body("50mb")` says it for some routes.

`listen` stops on Ctrl-C and SIGTERM. `serve(listener)` takes a port that is open already, and `serve_until(listener, future)` stops when you say so. `ready()` gives the app without a port, to ask it from inside the program or to put it behind another server, and `test()` the same for tests.

## Good to know

- While compiling: a misspelled option, or `{id}` in a path without an argument `id`, is an error.
- When the app starts: something that is not shared, two routes that cannot be told apart, or two arguments that read the body, is an error.
- A panic in a route is a 500 for that request. The connection and the others go on.
- `/users` and `/users/` are different paths.
- JSON has to come with the header `content-type: application/json`, so that another site cannot send it with a form.
- A route is still a function: call it in your tests, or from another one.
- `#[get]` also makes a type with the name of the function, so a module next to it needs another name.
- `Peer` and `req.ip()` give the proxy when there is one in front.

WebSockets, channels and presence are in `ax1s-realtime`. Not here yet: files from a folder, uploads in parts (`multipart`), and TLS. Put a proxy in front for TLS.
