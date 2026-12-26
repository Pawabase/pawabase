use crate::world::{World, alive, kill, options, process_of};
use axum::{body::Body, http::Request};
use kernel::testing::{PUBLISHABLE, SECRET};
use serde_json::{Value, json};
use std::time::{Duration, Instant};

const SAY: &str = "export default async (req: Request, ctx: any) => ({ user: ctx.user?.id ?? null, method: req.method, path: ctx.path })";

#[tokio::test(flavor = "multi_thread")]
async fn only_who_may_calls_it() {
    let world = World::new("access").await;
    for (name, access) in [
        ("open", json!("public")),
        ("keyed", json!("key")),
        ("members", json!("signed_in")),
        ("editors", json!(["editor"])),
    ] {
        world.function(name, SAY, json!({"access": access})).await;
    }
    let (nobody, anyone, ada, bob) = (
        world.anyone.with("", None),
        &world.anyone,
        world.person("ada", &["editor"]),
        world.person("bob", &["reader"]),
    );
    for (name, wanted) in [
        ("open", [200, 200, 200, 200, 200]),
        ("keyed", [401, 200, 200, 200, 200]),
        ("members", [401, 401, 200, 200, 200]),
        ("editors", [401, 401, 200, 403, 200]),
    ] {
        for (who, wanted) in [&nobody, anyone, &ada, &bob, &world.admin]
            .into_iter()
            .zip(wanted)
        {
            let answer = who.post(&format!("/functions/v1/{name}"), json!({})).await;
            assert_eq!(answer.status, wanted, "{name}: {}", answer.json());
        }
    }
    assert_eq!(
        ada.get("/functions/v1/editors/orders/42?x=1").await.json(),
        json!({"user": "ada", "method": "GET", "path": "/orders/42"})
    );
    assert_eq!(
        world.admin.get("/functions/v1/none").await.json()["error"],
        "no_function"
    );
    // managing takes a secret key by itself
    for path in [
        "functions",
        "functions/open",
        "values",
        "runs",
        "stats",
        "schedules",
    ] {
        assert_eq!(
            ada.get(&format!("/functions/v1/manage/{path}"))
                .await
                .status,
            403,
            "{path}"
        );
        assert_eq!(
            nobody
                .get(&format!("/functions/v1/manage/{path}"))
                .await
                .status,
            401,
            "{path}"
        );
    }
    assert_eq!(
        world
            .person("eve", &["admin"])
            .post(
                "/functions/v1/manage/functions",
                json!({"name": "x", "source": SAY})
            )
            .await
            .status,
        403
    );
    assert_eq!(
        world
            .person("eve", &[])
            .get("/webhooks/v1/manage/outgoing")
            .await
            .status,
        403
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn requests_and_answers_go_through_whole() {
    let world = World::new("whole").await;
    world.function("mirror", "export default async (req: Request) => new Response(await req.arrayBuffer(), { status: 201, headers: { 'content-type': 'application/octet-stream', 'x-got': req.headers.get('x-given') ?? '', 'x-query': new URL(req.url).search } })", json!({})).await;
    let raw: Vec<u8> = (0..200_000u32).map(|n| (n % 251) as u8).collect();
    let answer = world
        .anyone
        .send(
            Request::put("/functions/v1/mirror?a=1&b=%20")
                .header("x-given", "yes")
                .body(Body::from(raw.clone()))
                .unwrap(),
        )
        .await;
    assert_eq!(
        (
            answer.status.as_u16(),
            &answer.body == &raw,
            &answer.headers["x-got"],
            &answer.headers["x-query"]
        ),
        (
            201,
            true,
            &"yes".parse().unwrap(),
            &"?a=1&b=%20".parse().unwrap()
        )
    );
    let large = world
        .anyone
        .send(
            Request::post("/functions/v1/mirror")
                .body(Body::from(vec![0u8; (6 << 20) + 1]))
                .unwrap(),
        )
        .await;
    assert_eq!(large.status, 413);
    // a page made by a function is kept apart from Studio, which lives at the same address
    world.function("page", "export default () => new Response('<script>1</script>', { headers: { 'content-type': 'text/html' } })", json!({"access": "public"})).await;
    let page = world.anyone.get("/functions/v1/page").await;
    assert!(
        page.headers["content-security-policy"]
            .to_str()
            .unwrap()
            .starts_with("sandbox")
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn secrets_stay_with_the_project() {
    let world = World::new("secrets").await;
    assert_eq!(
        world
            .admin
            .ask(
                "PUT",
                "/functions/v1/manage/values",
                json!({"PAY_KEY": "sk_live_1", "OTHER": "2"})
            )
            .await
            .status,
        204
    );
    let list = world.admin.get("/functions/v1/manage/values").await;
    assert_eq!(
        list.json()["data"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v["name"].as_str().unwrap())
            .collect::<Vec<_>>(),
        ["OTHER", "PAY_KEY"]
    );
    assert!(!String::from_utf8_lossy(&list.body).contains("sk_live"));
    assert_eq!(
        world
            .number("SELECT count(*) FROM fn.env WHERE position('sk_live'::bytea IN sealed) > 0")
            .await,
        0
    );
    assert_eq!(
        world
            .admin
            .ask(
                "PUT",
                "/functions/v1/manage/values",
                json!({"PAWABASE_URL": "http://evil"})
            )
            .await
            .status,
        400
    );

    // everything the code can see
    world.function("look", "export default (req: Request, ctx: any) => { const seen: any = { env: ctx.env, headers: [...req.headers], globals: {} }; \
        for (const name of Object.getOwnPropertyNames(globalThis)) { try { seen.globals[name] = String((globalThis as any)[name]) } catch {} } \
        seen.process = typeof process === 'undefined' ? null : JSON.stringify((process as any).env); return seen }", json!({})).await;
    let answer = world
        .admin
        .send(
            Request::post("/functions/v1/look")
                .header("authorization", format!("Bearer {SECRET}"))
                .body(Body::empty())
                .unwrap(),
        )
        .await;
    let seen = String::from_utf8(answer.body.clone()).unwrap();
    assert_eq!(
        (
            answer.json()["env"]["PAY_KEY"].as_str(),
            answer.json()["env"]["PAWABASE_KEY"].as_str()
        ),
        (Some("sk_live_1"), Some(PUBLISHABLE))
    );
    for secret in [SECRET, "postgres://", &world.app.settings.secret] {
        assert!(!seen.contains(secret), "{secret} was seen");
    }

    assert_eq!(
        world
            .admin
            .ask("DELETE", "/functions/v1/manage/values/PAY_KEY", Value::Null)
            .await
            .status,
        204
    );
    assert!(world.call("look", json!({})).await.1["env"]["PAY_KEY"].is_null());
}

#[tokio::test(flavor = "multi_thread")]
async fn a_function_asks_as_whoever_called() {
    let world = World::new("bridge").await;
    const ASK: &str = "export default async (req: Request, ctx: any) => { const { as, path, method } = await req.json(); const word = (ctx as any).word; \
        try { const { data, error } = await ctx[as].from(path).select('*'); return data ?? { error } } catch (e: any) { return { threw: e.message } } }";
    world.function("ask", ASK, json!({})).await;
    world.function("ask-all", ASK, json!({"admin": true})).await;
    let ada = world.person("ada", &["editor"]);
    let seen = ada
        .post(
            "/functions/v1/ask",
            json!({"as": "pawabase", "path": "tasks"}),
        )
        .await
        .json()[0]
        .take();
    assert_eq!(
        (
            seen["caller"].as_str(),
            seen["credential"].as_str(),
            seen["depth"].as_i64()
        ),
        (Some("ada"), Some(r#"Function { name: "ask" }"#), Some(1)),
        "{seen}"
    );
    assert!(seen["path"].as_str().unwrap().starts_with("/rest/v1/tasks"));
    assert!(
        !seen["headers"].to_string().contains("x-call")
            && !seen["headers"].to_string().contains("x-word")
    );
    // admin is off until it is allowed, whoever asks
    let refused = world
        .admin
        .post("/functions/v1/ask", json!({"as": "admin", "path": "tasks"}))
        .await
        .json();
    assert!(
        refused
            .to_string()
            .contains("admin is off for this function"),
        "{refused}"
    );
    let all = ada
        .post(
            "/functions/v1/ask-all",
            json!({"as": "admin", "path": "tasks"}),
        )
        .await
        .json()[0]
        .take();
    assert_eq!(
        (all["caller"].clone(), all["credential"].as_str()),
        (Value::Null, Some(r#"Secret { id: "function:ask-all" }"#)),
        "{all}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn the_word_of_a_call_opens_nothing_else() {
    let world = World::new("word").await;
    // straight at the address, as code that knows how it works would
    const RAW: &str = "export default async (req: Request, ctx: any) => { const { to, word, body } = await req.json(); \
        const reply = await fetch('http://pawabase.internal' + to, { method: body ? 'POST' : 'GET', headers: { 'x-call': word, 'content-type': 'application/json', 'x-word': 'guess' }, body: body && JSON.stringify(body) }); return { status: reply.status, body: await reply.text() } }";
    world
        .function("raw", RAW, json!({"admin": true, "sql": true}))
        .await;
    for (to, body) in [
        ("/caller/rest/v1/tasks", Value::Null),
        ("/sql", json!({"text": "SELECT 1"})),
        ("/cache", json!({"do": "get", "key": "a"})),
        ("/emit", json!({"type": "a.b"})),
    ] {
        for word in ["", "guess"] {
            let (_, said) = world
                .call("raw", json!({"to": to, "word": word, "body": body}))
                .await;
            assert_eq!(said["status"], 401, "{to}: {said}");
        }
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn sql_only_when_allowed_and_only_the_projects_tables() {
    let world = World::new("sql").await;
    world.sql("CREATE TABLE public.notes (id int PRIMARY KEY, text text, tags text[], at timestamptz DEFAULT now()); INSERT INTO public.notes VALUES (1, 'one', '{a,b}'), (2, 'two', NULL); GRANT ALL ON public.notes TO pawabase_sql").await;
    const RUN: &str = "export default async (req: Request, ctx: any) => { const { text, values } = await req.json(); try { return { rows: await ctx.sql(text, values) } } catch (e: any) { return { threw: e.message } } }";
    world.function("run", RUN, json!({"sql": true})).await;
    world.function("not", RUN, json!({})).await;
    assert!(
        world
            .call("not", json!({"text": "SELECT 1", "values": []}))
            .await
            .1["threw"]
            .as_str()
            .unwrap()
            .contains("sql is off")
    );
    let run = async |text: &str, values: Value| {
        world
            .call("run", json!({"text": text, "values": values}))
            .await
            .1
    };
    assert_eq!(
        run("SELECT id, text, tags FROM notes WHERE id = $1", json!([1])).await["rows"],
        json!([{"id": 1, "text": "one", "tags": ["a", "b"]}])
    );
    assert_eq!(
        run(
            "INSERT INTO notes (id, text, tags) VALUES ($1, $2, $3) RETURNING id, tags",
            json!([3, "x'; DROP TABLE notes; --", ["q\"uo", "te"]])
        )
        .await["rows"],
        json!([{"id": 3, "tags": ["q\"uo", "te"]}])
    );
    assert_eq!(world.number("SELECT count(*) FROM notes").await, 3);
    // nothing of ours, no way back to another role, one statement at a time
    for text in [
        "SELECT * FROM fn.env",
        "SELECT * FROM pb.api_keys",
        "SET ROLE postgres",
        "RESET ROLE; SELECT * FROM fn.env",
        "SELECT 1; SELECT 2",
        "SELECT pg_read_file('/etc/passwd')",
        "CREATE ROLE x SUPERUSER",
        "COPY notes TO PROGRAM 'id'",
        "ALTER SYSTEM SET log_statement = 'all'",
    ] {
        let said = run(text, json!([])).await;
        assert!(said["threw"].is_string(), "{text}: {said}");
    }
    // a half-done transaction is not left for the next one
    run(
        "SELECT set_config('statement_timeout', '1', false)",
        json!([]),
    )
    .await;
    assert_eq!(
        run("SELECT pg_sleep(0.05)::text AS s", json!([])).await["rows"],
        json!([{"s": ""}])
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn cache_can_emit() {
    let world = World::new("small").await;
    world.function("small", "export default async (req: Request, ctx: any) => { const n = await ctx.cache.increment('n'); await ctx.cache.set('k', { a: [1] }, { ttl: 60 }); const k = await ctx.cache.get('k'); await ctx.cache.delete('k'); \
        return { n, k, gone: await ctx.cache.get('k') ?? null, id: await ctx.emit('order.paid', { id: 1 }), may: await ctx.can({ role: 'editor' }).catch((e: any) => e.message) } }", json!({})).await;
    let one = world.call("small", json!({})).await.1;
    assert_eq!(
        (&one["n"], &one["k"], &one["gone"]),
        (&json!(1), &json!({"a": [1]}), &Value::Null),
        "{one}"
    );
    assert_eq!(world.call("small", json!({})).await.1["n"], 2);
    assert_eq!(
        world
            .number("SELECT count(*) FROM pb.events WHERE type = 'order.paid' AND depth = 1")
            .await,
        2
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn failures_say_what_happened_and_harm_nobody_else() {
    let world = World::new("failures").await;
    world
        .function(
            "throws",
            "export default () => { throw new Error('no stock') }",
            json!({}),
        )
        .await;
    world
        .function(
            "stuck",
            "export default () => { for (;;) {} }",
            json!({"timeout": 1}),
        )
        .await;
    world.function("hungry", "export default () => { const kept: any[] = []; for (;;) kept.push(new Uint8Array(1 << 20).fill(1)) }", json!({})).await;
    world.function("fine", SAY, json!({})).await;
    let (stuck, hungry, fine) = tokio::join!(
        world.call("stuck", json!({})),
        world.call("hungry", json!({})),
        async {
            for _ in 0..5 {
                assert_eq!(world.call("fine", json!({})).await.0, 200);
            }
        }
    );
    let () = fine;
    assert_eq!(
        (stuck.0, stuck.1["error"].as_str()),
        (504, Some("function_timeout"))
    );
    assert_eq!(hungry.0 / 100, 5, "{}", hungry.1);
    let threw = world.anyone.post("/functions/v1/throws", json!({})).await;
    assert_eq!(threw.status, 500);
    let runs = world
        .until("/functions/v1/manage/runs?function=throws", 5, |r| {
            r["total"] == 1
        })
        .await;
    assert_eq!(
        (
            runs["data"][0]["state"].as_str(),
            runs["data"][0]["kind"].as_str()
        ),
        (Some("failed"), Some("call"))
    );
    let one = world
        .admin
        .get(&format!(
            "/functions/v1/manage/runs/{}",
            runs["data"][0]["id"].as_str().unwrap()
        ))
        .await
        .json();
    assert!(one["error"].as_str().unwrap().contains("no stock"), "{one}");
}

#[tokio::test(flavor = "multi_thread")]
async fn the_process_comes_back_and_goes_when_idle() {
    let world = World::with(
        "process",
        pawabase_functions::Options {
            idle: Duration::from_millis(1500),
            ..options()
        },
    )
    .await;
    world.function("fine", SAY, json!({})).await;
    world.function("slow", "export default async () => { await new Promise((done) => setTimeout(done, 5000)); return 1 }", json!({})).await;
    assert!(
        process_of(&world).await.is_none(),
        "it starts when it is needed"
    );
    assert_eq!(world.call("fine", json!({})).await.0, 200);
    let first = process_of(&world).await.unwrap();
    // what it was running fails, and only that
    let (slow, ()) = tokio::join!(world.call("slow", json!({})), async {
        tokio::time::sleep(Duration::from_millis(400)).await;
        kill(first);
    });
    assert_eq!(
        (slow.0, slow.1["error"].as_str()),
        (502, Some("function_crashed"))
    );
    assert_eq!(world.call("fine", json!({})).await.0, 200);
    let second = process_of(&world).await.unwrap();
    assert!(second != first && !alive(first));
    let started = Instant::now();
    while alive(second) {
        assert!(
            started.elapsed() < Duration::from_secs(8),
            "it is still there"
        );
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    assert!(process_of(&world).await.is_none());
    assert_eq!(world.call("fine", json!({})).await.0, 200);
}

#[tokio::test(flavor = "multi_thread")]
async fn another_part_can_ask_a_function() {
    let world = World::new("hooks").await;
    world.function("signup", "export default async (req: Request) => { const { email } = await req.json(); if (email.endsWith('@bad.com')) return Response.json({ message: 'Not with that address.' }, { status: 403 }); if (email === 'slow') await new Promise((d) => setTimeout(d, 4000)); return { claims: { plan: 'free' } } }", json!({})).await;
    let ask = pawabase_functions::asker(&world.app);
    assert_eq!(
        ask("signup".into(), json!({"email": "a@b.com"}))
            .await
            .unwrap(),
        json!({"claims": {"plan": "free"}})
    );
    let refused = ask("signup".into(), json!({"email": "a@bad.com"}))
        .await
        .unwrap_err();
    assert_eq!(
        (refused.status.as_u16(), refused.message.as_str()),
        (403, "Not with that address.")
    );
    let started = Instant::now();
    assert_eq!(
        ask("signup".into(), json!({"email": "slow"}))
            .await
            .unwrap_err()
            .status,
        503
    );
    assert!(started.elapsed() < Duration::from_millis(2500));
}
