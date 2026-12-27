//! All of them around one small app.
//!
//! `cargo run -p ax1s-middleware --example everything`, then `curl -i --compressed 127.0.0.1:3000`

use ax1s_http::{Axis, Result, get, options, routes};
use ax1s_middleware::{Bearer, Compress, Cors, Limit, Log, ReqId, RequestId, Secure, Timeout};

#[get("/")]
async fn home(id: ReqId) -> String {
    format!("This is request {id}. ").repeat(100)
}

#[get("/secret")]
async fn secret() -> &'static str {
    "Only with the token."
}

#[tokio::main]
async fn main() -> Result {
    tracing_subscriber::fmt().init();

    Axis::new(options! {
        routes: [home, get("/health", async || "fine")],
        groups: { "/admin": routes![secret].wrap(Bearer::new("let-me-in")) },
        wrap: [
            RequestId::new(),
            Log::new().skip("/health"),
            Cors::new().origin("http://localhost:5173").credentials(),
            Compress::new(),
            Secure::new(),
            Timeout::new("10s"),
            Limit::per_minute(100),
        ],
    })
    .listen("127.0.0.1:3000")
    .await
}
