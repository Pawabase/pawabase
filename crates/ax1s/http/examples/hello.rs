//! `cargo run -p ax1s-http --example hello`, then open http://127.0.0.1:3000/hello/Ada

use ax1s_http::{App, Json, Path, Result};
use serde::Serialize;

#[derive(Serialize)]
struct User {
    id: u64,
    name: String,
}

async fn show(Path(id): Path<u64>) -> Json<User> {
    Json(User { id, name: format!("User {id}") })
}

#[tokio::main]
async fn main() -> Result {
    let address = std::env::var("ADDRESS").unwrap_or_else(|_| "127.0.0.1:3000".into());
    App::new()
        .get("/", async || "Hello")
        .get("/hello/{name}", async |Path(name): Path<String>| format!("Hello, {name}"))
        .get("/users/{id}", show)
        .listen(address)
        .await
}
