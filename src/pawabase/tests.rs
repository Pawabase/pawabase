//! The whole program as a request sees it: every part installed, on a database of its own.

use crate::engine::testing::{Client, PUBLISHABLE, SECRET, app};
use ax1s_db::Executor;
use ax1s_http::{Axis, Body, Html, Method, get, options};
use serde_json::{Value, json};

macro_rules! ok {
    ($a:expr, $s:expr) => {{
        let a = $a;
        assert_eq!(a.status.as_u16(), $s, "{}", String::from_utf8_lossy(&a.body));
        a.json()
    }};
}

#[tokio::test(flavor = "multi_thread")]
async fn keys_settings_and_the_log() {
    let app = app("control", crate::parts::MIGRATIONS).await;
    let log = crate::control::request_log::Log::start(&app);
    let router = crate::parts::parts(&app).await.unwrap();
    let admin = Client::new(&app, router, SECRET);
    let app_key = admin.with(PUBLISHABLE, None);
    for path in ["healthz", "health", "health/v1", "auth/v1/health", "storage/v1/health"] {
        ok!(admin.with("", None).get(&format!("/{path}")).await, 200);
    }
    for path in ["overview", "logs", "keys", "audit", "events", "settings"] {
        ok!(admin.get(&format!("/control/v1/{path}")).await, 200);
        ok!(app_key.get(&format!("/control/v1/{path}")).await, 403);
        ok!(admin.with("", None).get(&format!("/control/v1/{path}")).await, 401);
    }
    // a key works at once, and stops at once
    let made =
        ok!(admin.post("/control/v1/keys", json!({"name": "server", "kind": "secret"})).await, 201);
    let key = made["key"].as_str().unwrap();
    assert!(
        !made["shown"].as_str().unwrap().contains(key)
            && !ok!(admin.get("/control/v1/keys").await, 200).to_string().contains(key)
    );
    ok!(admin.with(key, None).get("/control/v1/keys").await, 200);
    ok!(
        admin
            .ask(
                Method::DELETE.as_str(),
                &format!("/control/v1/keys/{}", made["id"].as_str().unwrap()),
                Value::Null
            )
            .await,
        204
    );
    ok!(admin.with(key, None).get("/control/v1/keys").await, 401);
    ok!(
        admin
            .ask(
                "PATCH",
                "/control/v1/settings",
                json!({"name": "Shop", "allowed_origins": ["https://shop.example/"]})
            )
            .await,
        200
    );
    assert_eq!(
        ok!(admin.get("/control/v1/settings").await, 200)["allowed_origins"],
        json!(["https://shop.example"])
    );
    for bad in ["shop.example", "https://shop.example/page", "javascript:alert(1)"] {
        ok!(
            admin.ask("PATCH", "/control/v1/settings", json!({"allowed_origins": [bad]})).await,
            400
        );
    }
    let audits = ok!(admin.get("/control/v1/audit?action=key.").await, 200);
    assert_eq!(
        (audits["total"].as_i64(), audits["data"][0]["action"].as_str()),
        (Some(2), Some("key.revoked"))
    );
    for n in 0..3 {
        log.write(crate::control::request_log::Line {
            at: chrono::Utc::now(),
            id: format!("r{n}"),
            service: "data",
            method: "GET".into(),
            path: "/rest/v1/x".into(),
            status: 200 + n * 150,
            us: 4000,
            ip: "203.0.113.7".into(),
            actor: None,
            user: None,
            agent: None,
            error: None,
            key: None,
            role: "anon",
            country: None,
            bytes_in: 0,
            bytes_out: 0,
            spans: vec![],
        });
    }
    log.finish(&app).await;
    let first = ok!(admin.get("/control/v1/logs?limit=2").await, 200);
    assert_eq!(
        (first["data"][0]["request"].as_str(), first["data"].as_array().unwrap().len()),
        (Some("r2"), 2)
    );
    assert_eq!(
        ok!(
            admin
                .get(&format!(
                    "/control/v1/logs?limit=2&before={}",
                    first["next"].as_str().unwrap()
                ))
                .await,
            200
        )["data"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        ok!(admin.get("/control/v1/logs?status=5xx").await, 200)["data"].as_array().unwrap().len(),
        1
    );
    let last = ok!(admin.get("/control/v1/overview").await, 200)["requests"]
        .as_array()
        .unwrap()
        .iter()
        .map(|m| m["count"].as_i64().unwrap())
        .sum::<i64>();
    assert_eq!(last, 3);
}

/// Pages people's files and functions make are kept apart from Studio; sign-in's own pages must still be able to send their form.
#[tokio::test(flavor = "multi_thread")]
async fn only_other_peoples_pages_are_kept_apart() {
    let app = app("edge", crate::parts::MIGRATIONS).await;
    let log = crate::control::request_log::Log::start(&app);
    let pages = options! {
        routes: [
            get("/auth/v1/authorize/google", async || Html("<p>hi")),
            get("/functions/v1/page", async || Html("<p>hi")),
        ],
    };
    let around = crate::server::http::around(&app, &log, pages).await.unwrap();
    let router = Axis::new(around).ready().unwrap();
    for (path, apart) in [("/auth/v1/authorize/google", false), ("/functions/v1/page", true)] {
        let answer = router.send(::http::Request::get(path).body(Body::empty()).unwrap()).await;
        let rules: Vec<_> = answer
            .headers()
            .get_all("content-security-policy")
            .iter()
            .filter_map(|v| v.to_str().ok())
            .collect();
        assert_eq!(rules.iter().any(|r| r.contains("sandbox")), apart, "{path}");
    }
}

#[tokio::test]
async fn studio_opens_at_every_address_of_its_own() {
    let built = std::env::temp_dir().join(format!("studio-{}", crate::engine::id()));
    std::fs::create_dir_all(built.join("assets")).unwrap();
    std::fs::write(built.join("_shell.html"), "<!doctype html>studio").unwrap();
    std::fs::write(built.join("assets/a.js"), "1").unwrap();
    let pages = crate::server::http::pages::Pages::open(&built);
    for (path, cache) in [
        ("/", "no-cache"),
        ("/auth", "no-cache"),
        ("/tables/notes", "no-cache"),
        ("/assets/a.js", "public, max-age=31536000, immutable"),
    ] {
        let answer = pages.answer(::http::Request::get(path).body(Body::empty()).unwrap()).await;
        assert_eq!(
            (answer.status().as_u16(), answer.headers()["cache-control"].to_str().unwrap()),
            (200, cache),
            "{path}"
        );
        assert!(answer.headers().contains_key("content-security-policy"), "{path}");
    }
    // a wrong address of the API is not a page
    let wrong = ::http::Request::get("/rest/v1/nothing").body(Body::empty()).unwrap();
    let wrong = pages.answer(wrong).await;
    assert_eq!(wrong.status(), 404);
    std::fs::remove_dir_all(built).unwrap();
}

#[tokio::test(flavor = "multi_thread")]
async fn the_status_page_is_there_only_when_published() {
    let app = app("statuspage", crate::parts::MIGRATIONS).await;
    let router = crate::parts::parts(&app).await.unwrap();
    let admin = Client::new(&app, router, SECRET);
    let anyone = admin.with("", None);
    ok!(anyone.get("/status-page").await, 404);
    let settings = json!({
        "enabled": true, "title": "Acme <script>", "description": "", "contact_url": "javascript:alert(1)",
        "components": [{"name": "Data API", "source": "data", "description": "Tables"}]
    });
    app.db
        .run(ax1s_db::sql!("INSERT INTO studio.kept (kind, name, id, body) VALUES ('page', 'status', 'p1', {settings})"))
        .await
        .unwrap();
    app.db
        .run(ax1s_db::sql!(
            "INSERT INTO control.sums VALUES (now(), 'tablo', 5, 30, 0, 0, 0, ARRAY[]::bigint[])"
        ))
        .await
        .unwrap();
    let shown = ok!(anyone.get("/status-page.json").await, 200);
    assert_eq!(
        (&shown["status"], &shown["components"][0]["uptime"]),
        (&json!("outage"), &json!(0.0))
    );
    let answer = anyone.get("/status-page").await;
    let html = String::from_utf8_lossy(&answer.body);
    assert_eq!(answer.status.as_u16(), 200);
    assert!(html.contains("Acme &lt;script&gt;") && !html.contains("javascript:"));
}

/// The tables as other programs change them: whatever `app.db` runs here, nobody tells the
/// server about.
#[tokio::test(flavor = "multi_thread")]
async fn rules_follow_the_tables() {
    let app = app("follow", crate::parts::MIGRATIONS).await;
    let router = crate::parts::parts(&app).await.unwrap();
    let admin = Client::new(&app, router, SECRET);
    let anyone = admin.with(PUBLISHABLE, None);
    let public = json!({"settings": {"operations": {"list": "public"}, "search": ["title"]}});
    let table =
        async |name: &str| ok!(admin.get(&format!("/rest/v1/manage/tables/{name}")).await, 200);

    // made elsewhere: there for secret keys, for nobody else
    app.db
        .script("CREATE TABLE notes (id serial PRIMARY KEY, title text); INSERT INTO notes (title) VALUES ('one')")
        .await
        .unwrap();
    ok!(admin.get("/rest/v1/notes").await, 404);
    app.notice().await.unwrap();
    assert_eq!(ok!(admin.get("/rest/v1/notes").await, 200)["data"][0]["title"], "one");
    ok!(anyone.get("/rest/v1/notes").await, 401);
    // and once opened it stays open under another name
    ok!(admin.ask("PATCH", "/rest/v1/manage/tables/notes", public.clone()).await, 200);
    ok!(anyone.get("/rest/v1/notes").await, 200);
    app.db.script("ALTER TABLE notes RENAME TO papers").await.unwrap();
    app.notice().await.unwrap();
    ok!(anyone.get("/rest/v1/notes").await, 404);
    ok!(anyone.get("/rest/v1/papers?q=one").await, 200);
    // another that takes the old name begins closed, and can be searched too
    app.db.script("CREATE TABLE notes (id serial PRIMARY KEY, title text)").await.unwrap();
    app.notice().await.unwrap();
    ok!(anyone.get("/rest/v1/notes").await, 401);
    ok!(admin.ask("PATCH", "/rest/v1/manage/tables/notes", public.clone()).await, 200);
    // two change names with each other
    ok!(
        admin
            .ask("PATCH", "/rest/v1/manage/tables/notes", json!({"settings": {"operations": {}}}))
            .await,
        200
    );
    app.db
        .script("ALTER TABLE notes RENAME TO x; ALTER TABLE papers RENAME TO notes; ALTER TABLE x RENAME TO papers")
        .await
        .unwrap();
    app.notice().await.unwrap();
    ok!(anyone.get("/rest/v1/notes").await, 200);
    ok!(anyone.get("/rest/v1/papers").await, 401);
    // dropped and made again: closed
    app.db
        .script("DROP TABLE notes; CREATE TABLE notes (id serial PRIMARY KEY, title text)")
        .await
        .unwrap();
    app.notice().await.unwrap();
    ok!(anyone.get("/rest/v1/notes").await, 401);
    // the same through the SQL editor, without waiting. It may only drop what is the project's
    app.db.script("ALTER TABLE notes OWNER TO pawabase_sql").await.unwrap();
    app.notice().await.unwrap();
    ok!(admin.ask("PATCH", "/rest/v1/manage/tables/notes", public.clone()).await, 200);
    let sql = "DROP TABLE notes; CREATE TABLE notes (id serial PRIMARY KEY, title text)";
    ok!(admin.post("/rest/v1/manage/sql", json!({"sql": sql, "write": true})).await, 200);
    ok!(anyone.get("/rest/v1/notes").await, 401);
    // what is changed before the server has seen another table is not said about that one
    app.db
        .script("DROP TABLE notes; CREATE TABLE notes (id serial PRIMARY KEY, title text)")
        .await
        .unwrap();
    ok!(admin.ask("PATCH", "/rest/v1/manage/tables/notes", public.clone()).await, 409);
    app.notice().await.unwrap();
    // taken out of the API, it stays out
    ok!(admin.ask("PATCH", "/rest/v1/manage/tables/notes", json!({"exposed": false})).await, 200);
    app.db.script("ALTER TABLE notes ADD COLUMN more text").await.unwrap();
    app.notice().await.unwrap();
    assert_eq!(table("notes").await["exposed"], false);
    ok!(admin.get("/rest/v1/notes").await, 404);
    ok!(admin.ask("PATCH", "/rest/v1/manage/tables/notes", json!({"exposed": true})).await, 200);
    ok!(admin.get("/rest/v1/notes").await, 200);

    // a restored database: every number is another one, and the names count
    ok!(admin.ask("PATCH", "/rest/v1/manage/tables/notes", public.clone()).await, 200);
    app.db
        .script(
            "UPDATE pb.settings SET value = '\"elsewhere\"' WHERE name = 'place';
            UPDATE pb.tables SET oid = 4000000000 + (random() * 1000)::int",
        )
        .await
        .unwrap();
    app.changed(crate::engine::app::Changed::Catalog).await.unwrap();
    ok!(anyone.get("/rest/v1/notes").await, 200);
    ok!(anyone.get("/rest/v1/papers").await, 401);
    // nothing changed, nothing is read again; statistics are no change
    let before = app.catalog();
    app.db.script("ANALYZE").await.unwrap();
    app.notice().await.unwrap();
    assert!(std::sync::Arc::ptr_eq(&before, &app.catalog()));
}

#[tokio::test(flavor = "multi_thread")]
async fn rules_follow_the_columns() {
    let app = app("follow_columns", crate::parts::MIGRATIONS).await;
    let router = crate::parts::parts(&app).await.unwrap();
    let admin = Client::new(&app, router, SECRET);
    let anyone = admin.with(PUBLISHABLE, None);
    let table =
        async |name: &str| ok!(admin.get(&format!("/rest/v1/manage/tables/{name}")).await, 200);
    app.db
        .script(
            "CREATE TABLE posts (id serial PRIMARY KEY, author uuid, other uuid, open boolean, secret text, title text);
            CREATE TABLE pages (id serial PRIMARY KEY, open boolean, shared boolean);
            INSERT INTO posts (open, secret, title) VALUES (true, 's', 't'), (false, 's', 'u')",
        )
        .await
        .unwrap();
    app.notice().await.unwrap();
    for (name, field) in [("mine", "open"), ("both", "open")] {
        let condition = json!({"eq": [format!("$record.{field}"), true]});
        ok!(
            admin
                .post("/rest/v1/manage/policies", json!({"name": name, "condition": condition}))
                .await,
            201
        );
    }
    let rules = json!({
        "operations": {
            "list": "mine",
            "get": {"not": {"eq": ["$record.open", false]}},
            "create": "both",
            "update": {"owner": "author"},
            "delete": {"any": [{"owner": "author"}, {"eq": ["$record.other", "$auth.user_id"]}]}
        },
        "owner_field": "author", "hidden": ["secret"], "search": ["title"]
    });
    ok!(admin.ask("PATCH", "/rest/v1/manage/tables/posts", json!({"settings": rules})).await, 200);
    let both = json!({"settings": {"operations": {"list": "both"}}});
    ok!(admin.ask("PATCH", "/rest/v1/manage/tables/pages", both).await, 200);
    assert_eq!(ok!(anyone.get("/rest/v1/posts").await, 200)["data"].as_array().unwrap().len(), 1);

    // two columns take each other's names, others get new ones
    app.db
        .script(
            "ALTER TABLE posts RENAME author TO x; ALTER TABLE posts RENAME other TO author;
            ALTER TABLE posts RENAME x TO other; ALTER TABLE posts RENAME secret TO hush;
            ALTER TABLE posts RENAME title TO name; ALTER TABLE posts RENAME open TO visible",
        )
        .await
        .unwrap();
    app.notice().await.unwrap();
    let now = table("posts").await;
    let s = &now["settings"];
    assert_eq!(s["operations"]["update"], json!({"owner": "other"}));
    assert_eq!(
        s["operations"]["delete"],
        json!({"any": [{"owner": "other"}, {"eq": ["$record.author", "$auth.user_id"]}]})
    );
    assert_eq!(
        (&s["owner_field"], &s["hidden"], &s["search"]),
        (&json!("other"), &json!(["hush"]), &json!(["name"]))
    );
    // its own policy went along; the one another table uses did not, and lets nobody in here
    let seen = ok!(anyone.get("/rest/v1/posts?q=t").await, 200);
    assert_eq!(seen["data"].as_array().unwrap().len(), 1);
    assert!(seen["data"][0].get("hush").is_none());
    assert_eq!(now["problems"].as_array().unwrap().len(), 1, "{now}");
    assert_eq!(now["problems"][0]["operation"], "create");
    ok!(anyone.post("/rest/v1/posts", json!({"name": "x", "visible": true})).await, 401);
    ok!(anyone.get("/rest/v1/pages").await, 200);

    // a column goes: its rules let nobody in, also those that would be true without it
    app.db.script("ALTER TABLE posts DROP visible, DROP hush, DROP other").await.unwrap();
    app.notice().await.unwrap();
    let now = table("posts").await;
    assert_eq!(now["problems"].as_array().unwrap().len(), 5, "{now}");
    assert_eq!(now["settings"]["owner_field"], Value::Null);
    let first = "/rest/v1/posts/1";
    for path in ["/rest/v1/posts", first] {
        assert!(!anyone.get(path).await.status.is_success());
        ok!(admin.get(path).await, 200);
    }
    // put back under its name, a hidden column is still hidden
    app.db
        .script("ALTER TABLE posts ADD hush text DEFAULT 'h', ADD visible boolean DEFAULT true")
        .await
        .unwrap();
    app.notice().await.unwrap();
    let seen = ok!(anyone.get(first).await, 200);
    assert!(seen.get("hush").is_none() && seen["name"] == "t", "{seen}");
    // another type that the policy cannot be asked about
    let inside = json!({"settings": {"operations": {"get": {"eq": ["$record.about.open", true]}}}});
    app.db.script("ALTER TABLE posts ADD about jsonb").await.unwrap();
    app.notice().await.unwrap();
    ok!(admin.ask("PATCH", "/rest/v1/manage/tables/posts", inside).await, 200);
    app.db.script("ALTER TABLE posts ALTER about TYPE text").await.unwrap();
    app.notice().await.unwrap();
    assert_eq!(table("posts").await["problems"][0]["operation"], "get");
}

/// What Studio wrote about a table goes where the table goes, and a table made elsewhere is
/// described at once.
#[tokio::test(flavor = "multi_thread")]
async fn studio_follows_the_tables() {
    let app = app("follow_studio", crate::parts::MIGRATIONS).await;
    let parts = crate::parts::parts(&app).await.unwrap();
    let inside = options! { with: [parts.clone()], share: [app.clone()], wrap: [crate::engine::access::identify] };
    let _ = app.router.set(Axis::new(inside).ready().unwrap());
    let admin = Client::new(&app, parts, SECRET);
    const AT: &str = "/studio/api/platform/resources";
    // two programs, one database
    let psql = async |sql: &str| app.db.script(sql).await.unwrap();
    let names = async || -> Vec<String> {
        let all = ok!(admin.get(AT).await, 200);
        all["data"]
            .as_array()
            .unwrap()
            .iter()
            .map(|t| t["name"].as_str().unwrap().to_owned())
            .collect()
    };

    psql("CREATE TABLE orders (id uuid PRIMARY KEY, buyer uuid, note text); CREATE TABLE \"Odd Name\" (id serial PRIMARY KEY, n int); CREATE TABLE pairs (a int, b int, PRIMARY KEY (a, b))").await;
    assert_eq!(names().await, ["Odd Name", "orders", "pairs"]);
    let mut orders = ok!(admin.get(&format!("{AT}/orders")).await, 200);
    assert_eq!((&orders["operations"], &orders["keyless"]), (&json!({}), &json!(false)));
    assert_eq!(ok!(admin.get(&format!("{AT}/pairs")).await, 200)["keyless"], true);
    // who may use it is all there is to say
    orders["operations"] = json!({"list": {"enabled": true, "policy": "owner"}});
    orders["owner_field"] = json!("buyer");
    for field in orders["fields"].as_array_mut().unwrap() {
        if field["name"] == "note" {
            field["description"] = json!("What they asked for");
        }
    }
    ok!(admin.ask("PUT", &format!("{AT}/orders"), orders).await, 200);
    let mut odd = ok!(admin.get(&format!("{AT}/Odd%20Name")).await, 200);
    odd["operations"] = json!({"list": {"enabled": true, "policy": "public"}});
    ok!(admin.ask("PUT", &format!("{AT}/Odd%20Name"), odd).await, 200);

    psql("ALTER TABLE orders RENAME note TO wish; ALTER TABLE orders RENAME buyer TO person; ALTER TABLE orders RENAME TO sales").await;
    assert_eq!(names().await, ["Odd Name", "pairs", "sales"]);
    let sales = ok!(admin.get(&format!("{AT}/sales")).await, 200);
    let wish = sales["fields"].as_array().unwrap().iter().find(|f| f["name"] == "wish").unwrap();
    assert_eq!(wish["description"], "What they asked for", "{sales}");
    assert_eq!((&sales["owner_field"], &sales["table"]), (&json!("person"), &json!("sales")));
    assert_eq!(sales["operations"]["list"]["policy"], "owner");
    psql("ALTER TABLE sales DROP person").await;
    let tables = ok!(admin.get("/studio/api/platform/database").await, 200);
    assert!(tables.to_string().contains("sales"));
    let sales = ok!(admin.get(&format!("{AT}/sales")).await, 200);
    assert_eq!(sales["problems"][0]["operation"], "list", "{sales}");

    // a program that makes a table with SQL and then says what it is still can
    psql("CREATE TABLE items (id uuid PRIMARY KEY, title text)").await;
    names().await;
    let items = json!({"name": "items", "id_type": "uuid", "timestamps": false, "fields": [{"name": "title", "type": "text"}], "operations": {"list": {"enabled": true, "policy": "public"}}});
    ok!(admin.post(AT, items.clone()).await, 200);
    ok!(admin.post(AT, items).await, 409);
    // put aside and brought back, its rules are there again; another with its name has none
    ok!(admin.post(&format!("{AT}/items/delete"), json!({"confirm": "items"})).await, 200);
    psql("CREATE TABLE items (id uuid PRIMARY KEY, title text)").await;
    assert_eq!(ok!(admin.get(&format!("{AT}/items")).await, 200)["operations"], json!({}));
    psql("DROP TABLE items").await;
    let deleted = ok!(admin.get("/studio/api/platform/schema/deleted").await, 200);
    let id = deleted["data"][0]["id"].as_str().unwrap();
    ok!(
        admin.post(&format!("/studio/api/platform/schema/deleted/{id}/restore"), json!({})).await,
        200
    );
    assert_eq!(
        ok!(admin.get(&format!("{AT}/items")).await, 200)["operations"]["list"]["policy"],
        "public"
    );
}
