//! `cargo run -p ax1s-http --example hello`, then open http://127.0.0.1:3000/hello/Ada

use ax1s_http::{Axis, Result, get, options};
use serde::Serialize;

#[derive(Serialize)]
struct User {
    id: u64,
    name: String,
}

#[get("/hello/{name}")]
async fn hello(name: String) -> String {
    format!("Hello, {name}")
}

#[get("/users/{id}")]
async fn show(id: u64) -> User {
    User { id, name: format!("User {id}") }
}

#[tokio::main]
async fn main() -> Result {
    let address = std::env::var("ADDRESS").unwrap_or_else(|_| "127.0.0.1:3000".into());
    Axis::new(options! { routes: [hello, show] }).listen(address).await
}
