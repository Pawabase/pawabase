# ax1s-middleware

What every web app needs around its routes, for [`ax1s-http`](../http): CORS, compression, limits,
timeouts, request ids, security headers and logging.

```sh
cargo add ax1s-middleware
```

```rust
use ax1s_http::{Axis, get, options};
use ax1s_middleware::{Compress, Cors, Limit, Log, RequestId, Secure, Timeout};

let app = Axis::new(options! {
    routes: [get("/", async || "hello")],
    wrap: [
        RequestId::new(),
        Log::new(),
        Cors::new().origin("https://example.com").credentials(),
        Compress::new(),
        Secure::new(),
        Timeout::new("10s"),
        Limit::per_minute(100),
    ],
});
```

The first one is the outermost: it sees the request first and the answer last.

## Cors

Nobody is allowed until you say who.

```rust
# use ax1s_middleware::Cors; use ax1s_http::Method;
Cors::new().origin("https://example.com").credentials();   // one site, with cookies
Cors::new().origins(["https://a.com", "https://b.com"]);
Cors::new().allow(|origin| origin.ends_with(".example.com"));
Cors::new().any();                                         // everyone, without cookies

Cors::new()
    .origin("https://example.com")
    .methods([Method::GET, Method::POST])                  // else GET HEAD POST PUT PATCH DELETE
    .headers(["authorization", "content-type"])            // else whatever is asked for
    .expose(["x-total"])                                   // what pages may read of your answers
    .max_age("10m");                                       // else an hour
```

`any()` with `credentials()` panics when the app starts, because every site on the web could then act
as whoever is signed in. So does an origin with a path or a `/` at the end: it would never match.

## Limit

```rust
use ax1s_http::RequestExt;
use ax1s_middleware::Limit;

Limit::per_second(10);
Limit::per_minute(100);
Limit::per_hour(1000);
Limit::new(5, "15m");                                      // five in fifteen minutes

Limit::per_minute(10).by(|req| req.header("x-api-key"));   // for each key
Limit::per_minute(10).by_owned(|req| Some(format!("{} {:?}", req.method(), req.ip())));
Limit::per_minute(100).behind(1);                          // one proxy in front of the app
Limit::per_minute(100).max_keys(1_000_000);                // else 100 000
```

- Callers are told apart by address. So is a request for which `by` finds nothing. IPv6 addresses
  count by their /64 network.
- All of them can come at once; then one more is allowed each time a share of the window has passed.
  In the first window there can be almost twice as many. This is the GCRA algorithm.
- `ratelimit-limit`, `ratelimit-remaining` and `ratelimit-reset` are in every answer, `retry-after` in
  a 429.
- **Behind a proxy, say so with `behind(n)`**, or all your visitors share one address. Give the right
  number: `X-Forwarded-For` is counted from the right, and what is further left can be a lie.
- A caller who can make up keys is never stopped. Put `by` behind what checks the key.

Counts are in the process. To share them between servers, use Redis (5 or newer) with the feature
`redis` (or `tls`, for `rediss://…`):

```rust
# use ax1s_middleware::Limit;
Limit::per_minute(100).redis("redis://127.0.0.1:6379").name("api");
```

When Redis does not answer within a quarter of a second, requests are **let through**, a warning is
logged, and Redis is left alone for a second. Keys are hashed before they are sent.

## Compress

Brotli or gzip, whichever the caller likes best, while the answer is being sent.

```rust
# use ax1s_middleware::Compress;
Compress::new().min("4kb").brotli(5).gzip(0);   // 0 turns one off
```

Left alone: answers under 1 KB, event streams, pictures, films and archives, parts of files, what is
compressed already, and what has `Cache-Control: no-transform`. Use that last one for answers that
hold a secret and repeat what the caller sent: their size can give the secret away (BREACH).

## The others

```rust
use ax1s_http::{Axis, get, options};
use ax1s_middleware::{Basic, Bearer, Log, ReqId, RequestId, Secure, Timeout};

#[get("/")]
async fn home(id: ReqId) -> String {
    format!("This is request {id}.")
}

let app = Axis::new(options! {
    routes: [home],
    wrap: [
        RequestId::new(),                       // X-Request-Id: kept if sane, else made
        Log::new().skip("/health"),             // method, path, route, status, ms, id
        Timeout::new("10s"),                    // 504, and the work is dropped
        Secure::new().csp("default-src 'self'").hsts("365d"),
    ],
});

Basic::new("admin", "a long password");         // one password for a page of your team
Bearer::new("a-long-random-token");             // one token for another server
```

- `Log` writes with `tracing`, so add a subscriber such as `tracing-subscriber`. 5xx is an error, 4xx
  a warning. The query is never written. What handlers log is in a span with the id.
- `Secure` sends `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy` and
  `Cross-Origin-Opener-Policy`. HTTPS only (`hsts`) and a content policy (`csp`) are sent when you ask
  for them. `set` and `without` change any of them, and a header set by a handler stays.
- `Timeout` runs until the answer begins. A handler that never reaches an `.await` cannot be stopped.

An example that runs: `cargo run -p ax1s-middleware --example everything`.
