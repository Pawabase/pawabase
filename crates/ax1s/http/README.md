# ax1s-http

A small, fast HTTP server. Say what you need as arguments, and return what you have.

```sh
cargo add ax1s-http
cargo add tokio --features macros,rt-multi-thread
```

```rust,no_run
use ax1s_http::{App, Path, Result};

#[tokio::main]
async fn main() -> Result {
    App::new()
        .get("/", async || "Hello")
        .get("/hello/{name}", async |Path(name): Path<String>| format!("Hello, {name}"))
        .listen("127.0.0.1:3000")
        .await
}
```

It runs on [hyper](https://hyper.rs) and speaks HTTP/1.1 and HTTP/2. `Request` and `Response` are those of the `http` crate.

## Arguments

| Argument | Reads |
| --- | --- |
| `Path<T>` | the parts of the path in braces: one value, a tuple, or a struct |
| `Query<T>` | what stands after the `?` |
| `Json<T>`, `Valid<T>`, `Form<T>` | the body; `Valid` also checks it with `ax1s-validate` |
| `Body`, `Bytes`, `String` | the body as a stream, bytes or text |
| `Use<T>` | what the app was given with `.with(…)` |
| `Given<T>` | what a middleware gave with `req.give(…)` |
| `Peer`, `Method`, `Uri`, `HeaderMap`, `Request` | the rest |
| `Option<T>` | any of them, except the body, when it is there |

What reads the body comes last. For arguments of your own, implement `FromParts` or `FromRequest`.

## Answers

Text, bytes, `Json`, `Html`, `Status`, `Redirect`, `Sse`, `Body::stream(…)`, a `Result` of these, or any of them with a status or headers in front:

```rust
use ax1s_http::{IntoResponse, Json, Status};

async fn create() -> impl IntoResponse {
    (Status::CREATED, [("cache-control", "no-store")], Json([1, 2, 3]))
}
```

An error answers with the status of its kind. What caused an internal error goes to the log and never to the person who asked.

## Settings

| | | Without it |
| --- | --- | --- |
| `.max_body("5mb")` | the largest body it takes | 2 MB |
| `.drain("30s")` | how long open requests may take when it stops | 30 s |
| `.max_connections(n)` | more have to wait | 50,000 |
| `.fallback(handler)` | answers what no route does | 404 |

`listen` stops on Ctrl-C and SIGTERM. `serve(listener)` takes a port that is open already, and `serve_until(listener, future)` stops when you say so.

## Good to know

- A missing `.with(…)`, or two routes that cannot be told apart, is an error when the app starts.
- A panic in a handler is a 500 for that request. The connection and the others go on.
- `/users` and `/users/` are different paths.
- `Json` wants the header `content-type: application/json`, so that another site cannot send it with a form.
- `Peer` and `req.ip()` give the proxy when there is one in front.

Not here yet: WebSockets, files from a folder, uploads in parts (`multipart`), and TLS. Put a proxy in front for TLS.
