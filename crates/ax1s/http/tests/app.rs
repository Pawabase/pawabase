//! An app as its users see it, without a port.

use ax1s_http::*;
use futures_util::{StreamExt, stream};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::sync::Arc;

#[derive(Debug, Serialize, Deserialize, PartialEq)]
struct User {
    id: u64,
    name: String,
}

#[derive(Deserialize)]
struct Find {
    text: String,
    page: Option<u32>,
}

async fn tag(req: Request, next: Next, name: &'static str) -> Response {
    let mut answer = next.run(req).await;
    let before = answer.headers().get("x-way").and_then(|v| v.to_str().ok()).unwrap_or("");
    let way = HeaderValue::from_str(&format!("{name}{before}")).unwrap();
    answer.headers_mut().insert("x-way", way);
    answer
}

async fn give_user(mut req: Request, next: Next) -> Result<Response> {
    if req.header("x-user").is_none() {
        return Err(Error::unauthorized("Sign in first."));
    }
    req.give(Arc::new("Ada".to_owned()));
    Ok(next.run(req).await)
}

fn app() -> TestApp {
    let users = Routes::new()
        .get("/", async || "list")
        .get("/{id}", async |Path(id): Path<u64>| Json(User { id, name: "Ada".into() }))
        .post("/", async |Json(user): Json<User>| (Status::CREATED, Json(user)))
        .get("/{id}/posts/{post}", async |Path((id, post)): Path<(u64, String)>| {
            format!("{id}:{post}")
        })
        .wrap(|req, next| tag(req, next, "c"));
    App::new()
        .wrap(|req, next| tag(req, next, "a"))
        .get("/", async || "Hello")
        .at("/users", users)
        .at(
            "/me",
            Routes::new()
                .get("/", async |Given(n): Given<Arc<String>>| n.to_string())
                .wrap(give_user),
        )
        .get("/files/{*path}", async |Path(path): Path<String>| path)
        .get("/search", async |Query(find): Query<Find>| format!("{} {:?}", find.text, find.page))
        .get("/shared", async |Use(n): Use<i32>, method: Method, req: Request| {
            format!("{n} {method} {}", req.route().unwrap_or_default())
        })
        .get("/panic", async || -> &'static str { panic!("on purpose") })
        .get("/secret", async || -> Result<String> {
            Ok(std::fs::read_to_string("/no/such/file")?)
        })
        .post("/size", async |body: String| body.len().to_string())
        .get("/go", async || Redirect::to("/"))
        .get("/live", async || {
            Sse::new(stream::iter([1, 2]).map(|n| Event::json(&n).name("n").id(n)))
        })
        .get("/headers", async || ([("x-one", "1")], Html("<b>")))
        .wrap(|req, next| tag(req, next, "b"))
        .with(7i32)
        .max_body("1kb")
        .test()
}

#[tokio::test]
async fn routes_and_arguments() {
    let app = app();
    assert_eq!(app.get("/").await.text(), "Hello");
    assert_eq!(app.get("/users").await.text(), "list");
    assert_eq!(app.get("/users/42").await.json::<User>().id, 42);
    assert_eq!(app.get("/users/42/posts/a%20b%2Fc").await.text(), "42:a b/c");
    assert_eq!(app.get("/files/a/b.txt").await.text(), "a/b.txt");
    assert_eq!(app.get("/search?text=a+b&page=2").await.text(), "a b Some(2)");
    assert_eq!(app.get("/shared").await.text(), "7 GET /shared");
    let user = User { id: 1, name: "Ünï".into() };
    let reply = app.post("/users").json(&user).await;
    assert_eq!((reply.status(), reply.json::<User>()), (Status::CREATED, user));
    assert_eq!(app.get("/go").await.header("location"), Some("/"));
    assert_eq!(app.get("/headers").await.header("x-one"), Some("1"));
    let live = app.get("/live").await;
    assert_eq!(live.text(), "id: 1\nevent: n\ndata: 1\n\nid: 2\nevent: n\ndata: 2\n\n");
}

#[tokio::test]
async fn mistakes_are_answered_clearly() {
    let app = app();
    let reply = app.get("/users/x").await;
    assert_eq!(reply.status(), 400);
    assert!(
        reply.json::<Value>()["message"].as_str().unwrap().contains("\"x\" is not"),
        "{reply:?}"
    );
    assert_eq!(app.get("/users/%ff").await.status(), 400);
    assert_eq!(app.get("/search").await.json::<Value>()["error"], "invalid_query");
    assert_eq!(app.post("/users").body("{}").await.json::<Value>()["error"], "not_json");
    assert_eq!(
        app.post("/users").json(&json!({"id": 1})).await.json::<Value>()["error"],
        "invalid_json"
    );
    assert_eq!(app.post("/size").body("x".repeat(1024)).await.text(), "1024");
    assert_eq!(app.post("/size").body("x".repeat(1025)).await.status(), 413);

    let reply = app.delete("/users/1").await;
    assert_eq!((reply.status().as_u16(), reply.header("allow")), (405, Some("GET, HEAD")));
    assert_eq!(app.head("/").await.status(), 200);

    for path in ["/panic", "/secret"] {
        let reply = app.get(path).await;
        assert_eq!(reply.header("x-way"), Some("ab"));
        assert_eq!(reply.status(), 500);
        assert_eq!(reply.json::<Value>()["message"], "Something went wrong.");
    }
}

#[tokio::test]
async fn layers_go_around_everything_in_order() {
    let app = app();
    assert_eq!(app.get("/").await.header("x-way"), Some("ab"));
    assert_eq!(app.get("/users/1").await.header("x-way"), Some("abc"));
    assert_eq!(app.get("/nothing").await.header("x-way"), Some("ab"));
    assert_eq!(app.put("/").await.header("x-way"), Some("ab"));
    assert_eq!(app.get("/me").await.status(), 401);
    assert_eq!(app.get("/me").header("x-user", "1").await.text(), "Ada");
}

fn why(app: App) -> String {
    let run = std::panic::AssertUnwindSafe(|| drop(app.test()));
    *std::panic::catch_unwind(run).unwrap_err().downcast::<String>().unwrap()
}

#[test]
fn an_app_that_cannot_work_says_so_when_it_starts() {
    #[derive(Clone)]
    struct Database;
    let missing = App::new().get("/users", async |Use(_): Use<Database>| ());
    assert_eq!(
        why(missing),
        "GET /users needs a Database, and the app was not given one. Add .with(…) with it."
    );
    let twice = App::new().get("/{a}", async || ()).get("/{b}", async || ());
    assert!(why(twice).contains("cannot be told apart from /{a}"));
    // Another method may use another name.
    App::new().get("/{a}", async || ()).post("/{b}", async || ()).test();
}
