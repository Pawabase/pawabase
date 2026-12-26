use ax1s_http::{App, Json, Path, Result};

#[derive(serde::Serialize)]
struct User {
    id: u64,
    name: &'static str,
}

#[tokio::main]
async fn main() -> Result {
    App::new()
        .get("/", async || "Hello")
        .get("/users/{id}", async |Path(id): Path<u64>| Json(User { id, name: "Ada" }))
        .post("/count", async |Json(list): Json<Vec<u64>>| list.len().to_string())
        .listen("127.0.0.1:18801")
        .await
}
