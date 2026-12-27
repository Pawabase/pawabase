use axum::{Json, Router, extract::Path, routing::{get, post}};

#[derive(serde::Serialize)]
struct User {
    id: u64,
    name: &'static str,
}

#[tokio::main]
async fn main() {
    let app = Router::new()
        .route("/", get(|| async { "Hello" }))
        .route("/users/{id}", get(|Path(id): Path<u64>| async move { Json(User { id, name: "Ada" }) }))
        .route("/count", post(|Json(list): Json<Vec<u64>>| async move { list.len().to_string() }));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:18802").await.unwrap();
    use axum::serve::ListenerExt;
    let listener = listener.tap_io(|stream| {
        let _ = stream.set_nodelay(true);
    });
    axum::serve(listener, app).await.unwrap();
}
