use ax1s_http::{Axis, Json, Result, get, options, post};

#[derive(serde::Serialize)]
struct User {
    id: u64,
    name: &'static str,
}

#[get("/")]
async fn home() -> &'static str {
    "Hello"
}

#[get("/users/{id}")]
async fn show(id: u64) -> User {
    User { id, name: "Ada" }
}

#[post("/count")]
async fn count(list: Json<Vec<u64>>) -> String {
    list.0.len().to_string()
}

#[tokio::main]
async fn main() -> Result {
    Axis::new(options! { routes: [home, show, count] }).listen("127.0.0.1:18801").await
}
