//! Functions with `#[get(…)]` above them: where arguments come from, and what answers become.

use ax1s_http::*;
use serde::Serialize;
use serde_json::{Value, json};
use std::sync::Arc;

#[derive(Clone)]
struct Db(&'static str);

#[derive(Serialize)]
struct User {
    id: i64,
    name: String,
}

#[derive(Input)]
#[serde(rename_all = "camelCase")]
struct NewUser {
    #[check(len(2..=50))]
    name: String,
    #[check(email)]
    work_email: String,
    #[serde(default)]
    tags: Vec<String>,
}

#[derive(Input)]
struct Find {
    text: String,
    #[check(range(1..=100))]
    page: Option<u32>,
}

#[derive(Debug, Input)]
#[serde(rename_all = "lowercase")]
enum Sort {
    Newest,
    Oldest,
}

#[derive(Input)]
struct Code(#[check(len(4))] String);

/// Read by serde only, as from another library.
#[derive(serde::Deserialize)]
struct Foreign(u8);

#[get("/users/{id}")]
async fn show(id: i64, db: Db) -> Result<User> {
    match id {
        0 => Err(Error::not_found("There is no such user.")),
        id => Ok(User { id, name: db.0.into() }),
    }
}

#[get("/users")]
async fn list(page: Option<u32>, tag: Vec<String>, sort: Option<Sort>, db: Db) -> String {
    format!("{page:?} {tag:?} {sort:?} {}", db.0)
}

#[post("/users", status = 201)]
async fn create(db: Db, new: NewUser) -> Result<User> {
    if new.name == "Eve" {
        return Err(Error::conflict("Eve is here already."));
    }
    Ok(User { id: 1, name: format!("{} {} {} {}", new.name, new.work_email, new.tags.len(), db.0) })
}

#[get("/find")]
async fn find(find: Find) -> String {
    format!("{} {:?}", find.text, find.page)
}

#[get("/codes/{code}")]
fn code(code: Code) -> String {
    code.0
}

#[get("/foreign/{n}")]
async fn foreign(n: Foreign) -> String {
    n.0.to_string()
}

#[delete("/users/{id}")]
async fn remove(_id: i64) {}

#[get("/maybe/{there}")]
async fn maybe(there: bool) -> Result<Option<User>> {
    Ok(there.then(|| User { id: 1, name: "Ada".into() }))
}

#[get("/word/{there}")]
async fn word(there: bool) -> Option<&'static str> {
    there.then_some("word")
}

#[get("/numbers")]
async fn numbers() -> Vec<u8> {
    vec![b'o', b'k']
}

#[get("/all")]
async fn all() -> Result<Vec<User>> {
    Ok(vec![User { id: 1, name: "Ada".into() }])
}

#[put("/accepted")]
async fn accepted(numbers: Json<Vec<u8>>, headers: HeaderMap) -> (Status, User) {
    let name = format!("{:?} {}", numbers.0, headers.len());
    (Status::ACCEPTED, User { id: 2, name })
}

#[get("/html")]
async fn html() -> impl IntoResponse {
    ([("x-one", "1")], Html("<b>"))
}

#[route(OPTIONS, "/any")]
async fn any() -> &'static str {
    "any"
}

/// The path of a group can have names too.
#[get("/teams/{team}")]
async fn team(org: String, team: u8) -> String {
    format!("{org} {team}")
}

fn app() -> TestApp {
    Axis::new(options! {
        routes: [
            show, list, create, find, code, foreign, remove, maybe, word, numbers, all, accepted,
            html, any,
        ],
        groups: { "/orgs/{org}": [team] },
        share: [Db("db")],
        fallback: async || (Status::NOT_FOUND, "Nothing here"),
    })
    .test()
}

#[tokio::test]
async fn arguments_come_from_where_their_type_says() {
    let app = app();
    assert_eq!(app.get("/users/7").await.json::<Value>(), json!({ "id": 7, "name": "db" }));
    let reply = app.get("/users?page=2&tag=a&tag=b%20c&sort=newest").await;
    assert_eq!(reply.text(), r#"Some(2) ["a", "b c"] Some(Newest) db"#);
    assert_eq!(app.get("/users").await.text(), "None [] None db");
    assert_eq!(app.get("/find?text=a+b&page=3").await.text(), "a b Some(3)");
    assert_eq!(app.get("/codes/a%20b1").await.text(), "a b1");
    assert_eq!(app.get("/foreign/9").await.text(), "9");
    assert_eq!(app.get("/orgs/blue%2Fred/teams/3").await.text(), "blue/red 3");
    // The path wins, whatever stands after the `?`.
    assert_eq!(app.get("/orgs/a/teams/3?org=b").await.text(), "a 3");
    let reply = app.post("/users").json(&json!({ "name": "Ada", "workEmail": "a@b.io" })).await;
    assert_eq!(reply.status(), 201);
    assert_eq!(reply.json::<Value>()["name"], "Ada a@b.io 0 db");
    assert_eq!(app.request(Method::OPTIONS, "/any").await.text(), "any");
}

#[tokio::test]
async fn what_is_returned_is_the_answer() {
    let app = app();
    assert_eq!(app.delete("/users/1").await.status(), 204);
    assert_eq!(app.get("/maybe/true").await.json::<Value>()["name"], "Ada");
    assert_eq!(app.get("/maybe/false").await.status(), 404);
    let reply = app.get("/word/true").await;
    assert_eq!(
        (reply.text().as_str(), reply.header("content-type")),
        ("word", Some("text/plain; charset=utf-8"))
    );
    assert_eq!(app.get("/word/false").await.status(), 404);
    assert_eq!(app.get("/numbers").await.text(), "ok");
    assert_eq!(app.get("/all").await.json::<Value>()[0]["id"], 1);
    let reply = app.put("/accepted").json(&[1, 2]).await;
    assert_eq!((reply.status().as_u16(), reply.json::<Value>()["id"].as_i64()), (202, Some(2)));
    assert_eq!(app.get("/html").await.header("x-one"), Some("1"));
    assert_eq!(app.get("/nowhere").await.text(), "Nothing here");
}

#[tokio::test]
async fn what_is_wrong_is_said() {
    let app = app();
    let wrong = async |path: &str| {
        let reply = app.get(path).await;
        let body = reply.json::<Value>();
        let text = |key: &str| body[key].as_str().unwrap_or_default().to_owned();
        (reply.status().as_u16(), text("error"), text("message"))
    };
    let (status, error, message) = wrong("/users/x").await;
    assert_eq!((status, error.as_str()), (400, "invalid_path"));
    assert_eq!(message, "`id` in the address is not right: \"x\" is not a whole number that fits.");
    assert_eq!(wrong("/users?page=-1").await.1, "invalid_query");
    assert!(wrong("/users?sort=best").await.2.contains("newest"));
    assert_eq!(wrong("/find").await.1, "invalid_query");
    assert_eq!(wrong("/find?text=a&page=0").await.1, "invalid");
    assert_eq!(wrong("/codes/abc").await.0, 400);
    assert_eq!(wrong("/users/0").await.0, 404);

    let reply = app.post("/users").json(&json!({ "name": "A", "workEmail": "a" })).await;
    let body = reply.json::<Value>();
    assert_eq!(reply.status(), 400);
    assert!(
        body["details"]["name"].is_array() && body["details"]["workEmail"].is_array(),
        "{body}"
    );
    assert_eq!(app.post("/users").body("{}").await.json::<Value>()["error"], "not_json");
    // A status for when it goes well does not hide what went wrong.
    let reply = app.post("/users").json(&json!({ "name": "Eve", "workEmail": "a@b.io" })).await;
    assert_eq!(reply.status(), 409);
}

fn why(options: Options) -> String {
    let run = std::panic::AssertUnwindSafe(|| drop(Axis::new(options).test()));
    *std::panic::catch_unwind(run).unwrap_err().downcast::<String>().unwrap()
}

#[test]
fn an_app_that_cannot_work_says_so_when_it_starts() {
    #[get("/{a}")]
    async fn a(a: String) -> String {
        a
    }
    #[get("/{b}")]
    async fn b(b: String) -> String {
        b
    }
    #[post("/twice")]
    async fn twice(new: NewUser, body: Body) -> String {
        drop((new.name, body));
        String::new()
    }
    assert_eq!(
        why(options! { routes: [show] }),
        "GET /users/{id} needs a Db, and the app does not have one. Add it to `share`. \
         Or derive `Input` for it, if it comes with the request."
    );
    assert!(why(options! { routes: [a, b] }).contains("cannot be told apart from /{a}"));
    assert!(why(options! { routes: [twice] }).contains("read the body"));
    let shared = [Arc::new(1), Arc::new(2)];
    let [one, two] = shared;
    assert!(why(options! { share: [one, two] }).contains("two of type Arc"));
    let missing = options! { routes: [get("/", async |Use(_): Use<Db>| ())] };
    assert!(why(missing).ends_with("Add it to `share`."));
    // Another method may use another name.
    Axis::new(options! { routes: [a, post("/{b}", async || ())] }).test();
}

#[test]
fn a_route_is_still_a_function() {
    assert_eq!(code(Code("abcd".into())), "abcd");
}
