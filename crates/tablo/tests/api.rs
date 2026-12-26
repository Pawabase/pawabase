use kernel::testing::{Client, PUBLISHABLE, SECRET, app};
use serde_json::{Value, json};
use std::sync::Arc;

async fn start(name: &str) -> (Arc<kernel::App>, Client) {
    let app = app(name, &[pawabase_tablo::MIGRATIONS]).await;
    let router = pawabase_tablo::install(&app).await.unwrap();
    let c = Client::new(&app, router, SECRET);
    (app, c)
}
fn token(app: &kernel::App, id: &str) -> String {
    let who = kernel::Caller {
        kind: "user".into(),
        id: id.into(),
        email: Some(format!("{id}@example.com")),
        aal: "aal1".into(),
        session: "s".into(),
        ..Default::default()
    };
    app.keys()
        .sign(&kernel::keys::issue(&who, &app.settings.public_url, 600))
}
macro_rules! ok {
    ($a:expr, $s:expr) => {{
        let a = $a;
        assert_eq!(
            a.status.as_u16(),
            $s,
            "{}",
            String::from_utf8_lossy(&a.body)
        );
        a.json()
    }};
}

async fn notes(c: &Client) {
    ok!(c.post("/rest/v1/manage/tables", json!({"name": "notes", "columns": [
        {"name": "id", "type": "uuid"}, {"name": "title", "type": "text", "nullable": false}, {"name": "body", "type": "text"}, {"name": "owner_id", "type": "text", "nullable": false},
        {"name": "stars", "type": "int", "default": 0, "nullable": false}, {"name": "tags", "type": "text[]"}, {"name": "secret", "type": "text"}, {"name": "extra", "type": "jsonb"},
        {"name": "state", "type": "text", "default": "it's new"}, {"name": "updated_at", "type": "timestamptz", "default": "now()"}],
        "settings": {"owner_field": "owner_id", "events": true, "hidden": ["secret"], "readonly": ["state"], "search": ["title", "body"],
            "operations": {"list": "owner", "get": "owner", "create": "authenticated", "update": "owner", "delete": "owner"}}})).await, 201);
    ok!(c.post("/rest/v1/manage/tables", json!({"name": "replies", "columns": [{"name": "text", "type": "text"}, {"name": "note_id", "type": "uuid", "references": {"table": "notes", "on_delete": "cascade"}}], "settings": {"operations": {"list": "public", "create": "public"}}})).await, 201);
}

#[tokio::test(flavor = "multi_thread")]
async fn rows_belong_to_who_made_them() {
    let (app, admin) = start("tablo_rows").await;
    notes(&admin).await;
    let (ann, ben, nobody) = (
        admin.with(PUBLISHABLE, Some(&token(&app, "ann"))),
        admin.with(PUBLISHABLE, Some(&token(&app, "ben"))),
        admin.with(PUBLISHABLE, None),
    );
    ok!(nobody.get("/rest/v1/notes").await, 401);
    ok!(
        nobody.post("/rest/v1/notes", json!({"title": "x"})).await,
        401
    );
    // whose it is cannot be claimed
    let note = ok!(ann.post("/rest/v1/notes", json!({"title": "Hello world", "owner_id": "ben", "tags": ["a", "b"], "extra": {"deep": {"n": 1}}})).await, 201);
    assert_eq!(
        (
            note["owner_id"].as_str(),
            note["state"].as_str(),
            note["stars"].as_i64()
        ),
        (Some("ann"), Some("it's new"), Some(0))
    );
    assert!(note.get("secret").is_none());
    let at = format!("/rest/v1/notes/{}", note["id"].as_str().unwrap());
    for bad in [
        json!({"secret": "x"}),
        json!({"state": "x"}),
        json!({"nope": 1}),
        json!({"stars": "many"}),
    ] {
        let mut b = bad;
        b["title"] = json!("t");
        ok!(ann.post("/rest/v1/notes", b).await, 422);
    }
    ok!(
        ann.post("/rest/v1/notes", json!({"body": "no title"}))
            .await,
        422
    );
    // someone else's is not there
    ok!(ben.get(&at).await, 404);
    ok!(ben.ask("PATCH", &at, json!({"title": "mine"})).await, 404);
    ok!(ben.ask("DELETE", &at, Value::Null).await, 404);
    assert_eq!(ok!(ben.get("/rest/v1/notes").await, 200)["data"], json!([]));
    // a hidden field cannot be asked about in any way
    for q in ["filter[secret]=eq.x", "sort=secret", "select=secret"] {
        ok!(ann.get(&format!("/rest/v1/notes?{q}")).await, 400);
    }
    let changed = ok!(
        ann.ask("PATCH", &at, json!({"stars": 5, "owner_id": "ben"}))
            .await,
        200
    );
    assert_eq!(
        (changed["stars"].as_i64(), changed["owner_id"].as_str()),
        (Some(5), Some("ann"))
    );
    assert_ne!(changed["updated_at"], note["updated_at"]);
    let whole = ok!(ann.ask("PUT", &at, json!({"title": "Whole"})).await, 200);
    assert_eq!(
        (
            whole["stars"].as_i64(),
            whole["tags"].is_null(),
            whole["owner_id"].as_str()
        ),
        (Some(0), true, Some("ann"))
    );
    // lists: all or none
    ok!(
        ann.post("/rest/v1/notes", json!([{"title": "one"}, {"title": null}]))
            .await,
        422
    );
    assert_eq!(ok!(ann.post("/rest/v1/notes", json!([{"title": "one", "stars": 1}, {"title": "two", "stars": 2}, {"title": "three", "stars": 3}])).await, 201).as_array().unwrap().len(), 3);
    let page = ok!(
        ann.get(
            "/rest/v1/notes?filter[stars]=gte.2&sort=-stars&select=title&per_page=1&count=true"
        )
        .await,
        200
    );
    assert_eq!(
        (
            page["total"].as_i64(),
            page["data"][0]["title"].as_str(),
            page["data"][0].as_object().unwrap().len()
        ),
        (Some(2), Some("three"), 2)
    );
    assert_eq!(
        ok!(ann.get("/rest/v1/notes?q=wor").await, 200)["data"],
        json!([])
    );
    assert_eq!(
        ok!(ann.get("/rest/v1/notes?q=who").await, 200)["data"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    for q in [
        "filter[title]=in.one,two",
        "filter[title]=ilike.*O*&filter[stars]=lt.3&filter[stars]=gt.0",
    ] {
        assert_eq!(
            ok!(ann.get(&format!("/rest/v1/notes?{q}")).await, 200)["data"]
                .as_array()
                .unwrap()
                .len(),
            2,
            "{q}"
        );
    }
    // every row once with a cursor, however they are sorted
    let (mut cursor, mut seen) = (String::new(), vec![]);
    loop {
        let p = ok!(
            ann.get(&format!(
                "/rest/v1/notes?sort=-body,stars&per_page=1&cursor={cursor}"
            ))
            .await,
            200
        );
        for r in p["data"].as_array().unwrap() {
            seen.push(r["id"].as_str().unwrap().to_owned());
        }
        match p["next"].as_str() {
            Some(n) => cursor = n.into(),
            None => break,
        }
    }
    let mut once = seen.clone();
    once.sort();
    once.dedup();
    assert_eq!((seen.len(), once.len()), (4, 4));
    // SQL in a value or a name is only a value or an unknown name
    ok!(
        ann.get("/rest/v1/notes?filter[title]=eq.%27%3B%20DROP%20TABLE%20notes%3B--")
            .await,
        200
    );
    ok!(
        ann.get("/rest/v1/notes?filter[title%22%3B--]=eq.1").await,
        400
    );
    ok!(ann.ask("DELETE", &at, Value::Null).await, 204);
    ok!(ann.get(&at).await, 404);
    // what changed was written down, by whom
    let client = app.db().await.unwrap();
    let events: Vec<(String, Option<String>)> = client
        .query("SELECT type, actor FROM pb.events ORDER BY seq", &[])
        .await
        .unwrap()
        .iter()
        .map(|r| (r.get(0), r.get(1)))
        .collect();
    assert_eq!(
        events.first().map(|(t, a)| (t.as_str(), a.as_deref())),
        Some(("notes.created", Some("ann@example.com")))
    );
    assert_eq!(
        events.last().map(|(t, _)| t.as_str()),
        Some("notes.deleted")
    );
    assert_eq!(events.len(), 7);
}

#[tokio::test(flavor = "multi_thread")]
async fn links_bring_only_what_may_be_seen() {
    let (app, admin) = start("tablo_links").await;
    notes(&admin).await;
    let (ann, ben) = (
        admin.with(PUBLISHABLE, Some(&token(&app, "ann"))),
        admin.with(PUBLISHABLE, Some(&token(&app, "ben"))),
    );
    let id = ok!(ann.post("/rest/v1/notes", json!({"title": "n"})).await, 201)["id"].clone();
    ok!(
        ben.post(
            "/rest/v1/replies",
            json!([{"text": "1", "note_id": id}, {"text": "2", "note_id": id}])
        )
        .await,
        201
    );
    ok!(
        ben.post(
            "/rest/v1/replies",
            json!({"text": "1", "note_id": "0196fd2f-0000-7000-8000-000000000000"})
        )
        .await,
        409
    );
    assert_eq!(
        ok!(ben.get("/rest/v1/replies?expand=note").await, 200)["data"][0]["note"],
        Value::Null
    );
    let seen = ok!(ann.get("/rest/v1/replies?expand=note").await, 200);
    assert_eq!(seen["data"][0]["note"]["title"], "n");
    assert!(seen["data"][0]["note"].get("secret").is_none());
    assert_eq!(
        ok!(ann.get("/rest/v1/notes?expand=replies").await, 200)["data"][0]["replies"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    ok!(ann.get("/rest/v1/notes?expand=nothing").await, 400);
}

#[tokio::test(flavor = "multi_thread")]
async fn several_changes_or_none() {
    let (app, admin) = start("tablo_batch").await;
    notes(&admin).await;
    let (ann, ben) = (
        admin.with(PUBLISHABLE, Some(&token(&app, "ann"))),
        admin.with(PUBLISHABLE, Some(&token(&app, "ben"))),
    );
    let id = ok!(ann.post("/rest/v1/notes", json!({"title": "n"})).await, 201)["id"].clone();
    ok!(ben.post("/rest/v1/batch", json!([{"method": "POST", "table": "notes", "data": {"title": "b"}}, {"method": "DELETE", "table": "notes", "id": id}])).await, 404);
    assert_eq!(ok!(ben.get("/rest/v1/notes").await, 200)["data"], json!([]));
    let done = ok!(ann.post("/rest/v1/batch", json!([{"method": "PATCH", "table": "notes", "id": id, "data": {"title": "m"}}, {"method": "DELETE", "table": "notes", "id": id}])).await, 200);
    assert_eq!(
        (done["data"][0]["title"].as_str(), done["data"][1].is_null()),
        (Some("m"), true)
    );
    // the same row twice is changed, unless it is someone else's
    ok!(
        admin
            .ask(
                "PATCH",
                "/rest/v1/manage/tables/notes/columns/title",
                json!({"unique": true})
            )
            .await,
        200
    );
    ok!(
        ann.post("/rest/v1/notes", json!({"title": "k", "stars": 1}))
            .await,
        201
    );
    assert_eq!(
        ok!(
            ann.post(
                "/rest/v1/notes?on_conflict=title",
                json!({"title": "k", "stars": 9})
            )
            .await,
            201
        )["stars"],
        9
    );
    ok!(
        ben.post(
            "/rest/v1/notes?on_conflict=title",
            json!({"title": "k", "stars": 0})
        )
        .await,
        403
    );
    ok!(ben.post("/rest/v1/notes", json!({"title": "k"})).await, 409);
}

#[tokio::test(flavor = "multi_thread")]
async fn tables_change_shape() {
    let (_, admin) = start("tablo_shape").await;
    notes(&admin).await;
    ok!(
        admin
            .with(PUBLISHABLE, None)
            .get("/rest/v1/manage/tables")
            .await,
        403
    );
    let t = "/rest/v1/manage/tables/notes";
    ok!(
        admin
            .post(
                &format!("{t}/columns"),
                json!({"name": "due", "type": "date", "default": "current_date"})
            )
            .await,
        201
    );
    for bad in [
        json!({"name": "x\"; DROP TABLE notes", "type": "text"}),
        json!({"name": "y", "type": "text); DROP TABLE notes; --"}),
        json!({"name": "y", "type": "blob"}),
    ] {
        ok!(admin.post(&format!("{t}/columns"), bad).await, 400);
    }
    ok!(
        admin
            .post(
                &format!("{t}/columns"),
                json!({"name": "z", "type": "text", "default": "'); DROP TABLE notes; --"})
            )
            .await,
        201
    );
    // a renamed field keeps its place in policies, search and the rest
    let now = ok!(
        admin
            .ask(
                "PATCH",
                &format!("{t}/columns/owner_id"),
                json!({"rename": "author"})
            )
            .await,
        200
    );
    assert_eq!(now["settings"]["owner_field"], "author");
    ok!(
        admin
            .ask("DELETE", &format!("{t}/columns/id"), Value::Null)
            .await,
        409
    );
    ok!(
        admin
            .ask("DELETE", &format!("{t}/columns/body"), Value::Null)
            .await,
        204
    );
    assert_eq!(
        ok!(admin.get(t).await, 200)["settings"]["search"],
        json!(["title"])
    );
    ok!(
        admin
            .post(
                "/rest/v1/notes",
                json!({"title": "found me", "author": "x"})
            )
            .await,
        201
    );
    assert_eq!(
        ok!(admin.get("/rest/v1/notes?q=found").await, 200)["data"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert!(
        ok!(admin.get(&format!("{t}/indexes")).await, 200)["data"]
            .as_array()
            .unwrap()
            .iter()
            .any(|i| i["columns"] == json!(["author"])),
        "whose a row is, is looked up all the time"
    );
    let index = ok!(
        admin
            .post(
                &format!("{t}/indexes"),
                json!({"columns": ["author", "stars"]})
            )
            .await,
        201
    );
    assert!(
        ok!(admin.get(&format!("{t}/indexes")).await, 200)["data"]
            .as_array()
            .unwrap()
            .iter()
            .any(|i| i["name"] == index["name"] && i["columns"] == json!(["author", "stars"]))
    );
    ok!(
        admin
            .ask(
                "DELETE",
                &format!("{t}/indexes/{}", index["name"].as_str().unwrap()),
                Value::Null
            )
            .await,
        204
    );
    ok!(admin.ask("DELETE", t, Value::Null).await, 409);
    ok!(admin.ask("PATCH", t, json!({"rename": "pages"})).await, 200);
    assert_eq!(
        ok!(admin.get("/rest/v1/pages?q=found").await, 200)["data"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    ok!(
        admin
            .ask("DELETE", "/rest/v1/manage/tables/replies", Value::Null)
            .await,
        204
    );
    ok!(
        admin
            .ask("DELETE", "/rest/v1/manage/tables/pages", Value::Null)
            .await,
        204
    );
    ok!(admin.get("/rest/v1/pages").await, 404);
    // settings that do not fit leave no table behind
    ok!(admin.post("/rest/v1/manage/tables", json!({"name": "odd", "settings": {"operations": {"list": {"eq": ["$record.none", 1]}}}})).await, 400);
    ok!(admin.get("/rest/v1/manage/tables/odd").await, 404);
}

#[tokio::test(flavor = "multi_thread")]
async fn policies_and_sql() {
    let (app, admin) = start("tablo_policies").await;
    notes(&admin).await;
    let p = "/rest/v1/manage/policies";
    ok!(
        admin
            .post(
                p,
                json!({"name": "starred", "condition": {"gte": ["$record.stars", 3]}})
            )
            .await,
        201
    );
    ok!(
        admin
            .post(
                p,
                json!({"name": "circle", "condition": {"policy": "circle"}})
            )
            .await,
        400
    );
    ok!(
        admin
            .post(
                p,
                json!({"name": "lost", "condition": {"policy": "nowhere"}})
            )
            .await,
        400
    );
    ok!(admin.ask("PATCH", "/rest/v1/manage/tables/notes", json!({"settings": {"operations": {"list": {"any": ["owner", "starred"]}, "create": "authenticated"}}})).await, 200);
    let ben = admin.with(PUBLISHABLE, Some(&token(&app, "ben")));
    ok!(admin.post("/rest/v1/notes", json!([{"title": "a", "owner_id": "ann", "stars": 5}, {"title": "b", "owner_id": "ann", "stars": 1}])).await, 201);
    assert_eq!(
        ok!(ben.get("/rest/v1/notes").await, 200)["data"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    ok!(
        admin
            .ask("DELETE", &format!("{p}/starred"), Value::Null)
            .await,
        409
    );
    ok!(
        admin
            .ask(
                "PATCH",
                &format!("{p}/starred"),
                json!({"condition": {"gte": ["$record.stars", 1]}})
            )
            .await,
        200
    );
    assert_eq!(
        ok!(ben.get("/rest/v1/notes").await, 200)["data"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    ok!(
        admin
            .ask(
                "PATCH",
                &format!("{p}/starred"),
                json!({"condition": {"gte": ["$record.nope", 1]}})
            )
            .await,
        409
    );
    let tried = ok!(admin.post(&format!("{p}/try"), json!({"policy": "starred", "table": "notes", "record": {"stars": 0}, "caller": {"authenticated": true}})).await, 200);
    assert_eq!(tried["allowed"], false);
    let sql = |text: &str, write: bool| {
        let (admin, body) = (admin.clone(), json!({"sql": text, "write": write}));
        async move { admin.post("/rest/v1/manage/sql", body).await }
    };
    let got = ok!(
        sql(
            "SELECT title, stars, extra FROM notes ORDER BY stars",
            false
        )
        .await,
        200
    );
    assert_eq!(
        (got["rows"][1][1].clone(), got["columns"][1]["type"].clone()),
        (json!(5), json!("int4"))
    );
    // reading cannot change anything, and nothing of ours can be reached
    for bad in ["DELETE FROM notes", "COMMIT; DELETE FROM notes"] {
        assert_ne!(sql(bad, false).await.status, 200, "{bad}");
    }
    for bad in [
        "SELECT * FROM pb.signing_keys",
        "RESET ROLE; SELECT * FROM pb.api_keys",
        "SET ROLE postgres; SELECT 1",
        "DO $$ BEGIN RESET ROLE; PERFORM * FROM pb.api_keys; END $$",
        "CREATE ROLE x",
        "COPY notes TO PROGRAM 'cat'",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT rolpassword FROM pg_authid",
    ] {
        let a = sql(bad, true).await;
        assert!(
            a.status.is_client_error(),
            "{bad}: {}",
            String::from_utf8_lossy(&a.body)
        );
    }
    ok!(
        sql(
            "UPDATE notes SET stars = 0; CREATE TABLE by_hand (id bigint PRIMARY KEY, n int)",
            true
        )
        .await,
        200
    );
    ok!(admin.get("/rest/v1/by_hand").await, 404);
    ok!(
        admin
            .ask(
                "PATCH",
                "/rest/v1/manage/tables/by_hand",
                json!({"exposed": true})
            )
            .await,
        200
    );
    ok!(admin.get("/rest/v1/by_hand").await, 200);
    ok!(
        admin.with(PUBLISHABLE, None).get("/rest/v1/by_hand").await,
        401
    );
    let many = ok!(sql("SELECT generate_series(1, 5000)", false).await, 200);
    assert_eq!(
        (
            many["rows"].as_array().unwrap().len(),
            many["more"].as_bool()
        ),
        (1000, Some(true))
    );
    assert_eq!(sql("SELECT nothing", false).await.status, 400);
    assert!(
        ok!(admin.get("/rest/v1/manage/types").await, 200)
            .as_str()
            .unwrap()
            .contains("title: string;")
    );
    assert!(
        ok!(admin.get("/rest/v1/manage/openapi").await, 200)["paths"]["/rest/v1/notes/{id}"]
            .is_object()
    );
}
