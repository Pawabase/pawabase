//! All of them around one small app.
//!
//! `cargo run -p ax1s-middleware --example everything`, then `curl -i --compressed 127.0.0.1:3000`

use ax1s_core::Result;
use ax1s_http::{App, Routes};
use ax1s_middleware::{Bearer, Compress, Cors, Limit, Log, ReqId, RequestId, Secure, Timeout};

#[tokio::main]
async fn main() -> Result {
    tracing_subscriber::fmt().init();

    let admin = Routes::new()
        .wrap(Bearer::new("let-me-in"))
        .get("/secret", async || "Only with the token.");

    let app = App::new()
        .wrap(RequestId::new())
        .wrap(Log::new().skip("/health"))
        .wrap(Cors::new().origin("http://localhost:5173").credentials())
        .wrap(Compress::new())
        .wrap(Secure::new())
        .wrap(Timeout::new("10s"))
        .wrap(Limit::per_minute(100))
        .get("/", async |id: ReqId| {
            format!("This is request {id}. ").repeat(100)
        })
        .get("/health", async || "fine")
        .at("/admin", admin);

    app.listen("127.0.0.1:3000").await
}
