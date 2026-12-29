//! Moving a Supabase project here, against a small one made for it.

use ax1s_db::{Db, Sql};
use ax1s_http::{Axis, HeaderMap, Path, get, options};
use pawabase::{
    engine::{
        App,
        testing::{self, Client, PUBLISHABLE, SECRET},
    },
    parts,
};
use serde_json::{Value, json};
use std::{sync::Arc, time::Duration};
use tokio::net::TcpListener;

const ADA: &str = "11111111-1111-4111-8111-111111111111";
const BOB: &str = "22222222-2222-4222-8222-222222222222";
const EVE: &str = "33333333-3333-4333-8333-333333333333";

/// What Supabase puts in a project's database, as far as it is looked at, and an app's tables.
const THEIRS: &str = r#"
DO $$ BEGIN CREATE ROLE anon; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$;
DO $$ BEGIN CREATE ROLE authenticated; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$;
CREATE SCHEMA auth; CREATE SCHEMA storage; CREATE SCHEMA extensions; CREATE SCHEMA shop;
CREATE EXTENSION "uuid-ossp" SCHEMA extensions; CREATE EXTENSION pgcrypto SCHEMA extensions;
CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE AS $$ SELECT NULL::uuid $$;
CREATE FUNCTION auth.jwt() RETURNS jsonb LANGUAGE sql STABLE AS $$ SELECT '{}'::jsonb $$;
CREATE FUNCTION storage.foldername(name text) RETURNS text[] LANGUAGE sql IMMUTABLE AS $$ SELECT string_to_array(name, '/') $$;
CREATE TABLE auth.users (id uuid PRIMARY KEY, email text, phone text, encrypted_password text, email_confirmed_at timestamptz,
  raw_user_meta_data jsonb, raw_app_meta_data jsonb, created_at timestamptz, last_sign_in_at timestamptz, banned_until timestamptz,
  deleted_at timestamptz, is_anonymous boolean NOT NULL DEFAULT false);
CREATE TABLE auth.identities (id uuid DEFAULT gen_random_uuid(), user_id uuid, provider text, provider_id text, identity_data jsonb);
CREATE TABLE auth.mfa_factors (user_id uuid, factor_type text, status text, secret text, created_at timestamptz DEFAULT now());
CREATE TABLE storage.buckets (id text PRIMARY KEY, name text, public boolean, file_size_limit bigint, allowed_mime_types text[]);
CREATE TABLE storage.objects (id uuid DEFAULT gen_random_uuid(), bucket_id text, name text, owner_id text, metadata jsonb);
ALTER TABLE storage.objects ENABLE ROW LEVEL SECURITY;
CREATE POLICY own ON storage.objects FOR ALL TO authenticated USING (bucket_id = 'Avatars' AND (storage.foldername(name))[1] = auth.uid()::text);
INSERT INTO storage.buckets VALUES ('Avatars', 'Avatars', false, 1000, '{text/plain}');
INSERT INTO storage.objects (bucket_id, name, owner_id, metadata) VALUES
  ('Avatars', '11111111-1111-4111-8111-111111111111/a b.txt', '11111111-1111-4111-8111-111111111111', '{"size": 5, "mimetype": "text/plain"}'),
  ('Avatars', 'missing.txt', NULL, '{"size": 5, "mimetype": "text/plain"}');

CREATE TYPE public.mood AS ENUM ('good', 'it''s bad');
CREATE FUNCTION public.is_admin() RETURNS boolean LANGUAGE sql STABLE AS $$ SELECT false $$;
CREATE TABLE public.posts (id uuid PRIMARY KEY DEFAULT extensions.uuid_generate_v4(), user_id uuid NOT NULL DEFAULT auth.uid() REFERENCES auth.users ON DELETE CASCADE,
  title text NOT NULL, mood public.mood DEFAULT 'good', open boolean NOT NULL DEFAULT false, price numeric, tags text[], big text,
  twice text GENERATED ALWAYS AS (title || title) STORED, created_at timestamptz NOT NULL DEFAULT now(), CONSTRAINT short CHECK (length(title) < 100));
CREATE TABLE public.comments (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, post uuid REFERENCES public.posts ON DELETE CASCADE, "bodyText" text);
CREATE INDEX comments_post ON public.comments (post);
CREATE TABLE public.likes (user_id uuid, post uuid REFERENCES public.posts, PRIMARY KEY (user_id, post));
CREATE TABLE shop.posts (id serial PRIMARY KEY, name text);
CREATE TABLE public.days (at date NOT NULL, n int, PRIMARY KEY (at, n)) PARTITION BY RANGE (at);
CREATE TABLE public.days_1 PARTITION OF public.days FOR VALUES FROM ('2024-01-01') TO ('2025-01-01');
CREATE TABLE public.days_2 PARTITION OF public.days FOR VALUES FROM ('2025-01-01') TO ('2026-01-01');
CREATE VIEW public.latest AS SELECT * FROM public.posts;
ALTER TABLE public.posts ENABLE ROW LEVEL SECURITY; ALTER TABLE public.comments ENABLE ROW LEVEL SECURITY; ALTER TABLE public.likes ENABLE ROW LEVEL SECURITY;
CREATE POLICY read ON public.posts FOR SELECT USING (open OR (SELECT auth.uid()) = user_id OR (auth.jwt() -> 'app_metadata' ->> 'role') = 'editor' OR public.is_admin());
CREATE POLICY own ON public.posts FOR ALL TO authenticated USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);
CREATE POLICY read ON public.comments FOR SELECT USING (EXISTS (SELECT 1 FROM public.posts p WHERE p.id = post));
GRANT USAGE ON SCHEMA public TO anon, authenticated; GRANT ALL ON ALL TABLES IN SCHEMA public TO anon, authenticated;
"#;

/// Rows, with what a careless copy would lose.
const ROWS: &str = r#"
INSERT INTO auth.users VALUES
  ('11111111-1111-4111-8111-111111111111', 'Ada@example.com', NULL, '{hash}', now(), '{"full_name": "Ada"}', '{"provider": "email", "role": "editor"}', '2020-01-02', NULL, NULL, NULL, false),
  ('22222222-2222-4222-8222-222222222222', NULL, '15551234567', NULL, NULL, '{}', '{}', now(), NULL, now() + interval '1 day', NULL, false),
  ('33333333-3333-4333-8333-333333333333', 'taken@example.com', NULL, NULL, NULL, '{}', '{}', now(), NULL, NULL, NULL, false),
  (gen_random_uuid(), NULL, NULL, NULL, NULL, '{}', '{}', now(), NULL, NULL, NULL, true);
INSERT INTO auth.identities (user_id, provider, provider_id, identity_data) VALUES ('11111111-1111-4111-8111-111111111111', 'azure', 'ms-1', '{"email": "ada@example.com"}');
INSERT INTO auth.mfa_factors (user_id, factor_type, status, secret) VALUES ('22222222-2222-4222-8222-222222222222', 'totp', 'verified', 'MZXW6YTBOI');
INSERT INTO public.posts (id, user_id, title, mood, open, price, tags, big) VALUES
  ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '11111111-1111-4111-8111-111111111111', 'Hers', 'it''s bad', false, 123456789012345678901234567890.123456789, '{a,"b c",NULL}', repeat('x', 100000)),
  ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', '22222222-2222-4222-8222-222222222222', 'Open', NULL, true, 'NaN', '{}', NULL);
INSERT INTO public.posts (user_id, title) SELECT '22222222-2222-4222-8222-222222222222', 'n' || n FROM generate_series(1, 3000) n;
INSERT INTO public.comments (post, "bodyText") VALUES ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'hi'), (NULL, NULL);
INSERT INTO public.likes VALUES ('11111111-1111-4111-8111-111111111111', 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb');
INSERT INTO shop.posts (name) VALUES ('one'), ('two');
INSERT INTO public.days VALUES ('2024-05-05', 1), ('2025-05-05', 2);
"#;

/// The database of a Supabase project, and the address of its files.
async fn supabase(name: &str) -> (Db, String, String) {
    let to = testing::settings(name).database_url;
    let server = to.rsplit_once('/').unwrap().0.to_owned() + "/postgres";
    let admin = Db::options(server).connections(1).connect().await.unwrap();
    admin.script(&format!("DROP DATABASE IF EXISTS {name} WITH (FORCE)")).await.unwrap();
    admin.script(&format!("CREATE DATABASE {name}")).await.unwrap();
    let db = Db::connect(&to).await.unwrap();
    db.script(THEIRS).await.unwrap();
    // a password as Supabase keeps it
    let hash = "SELECT extensions.crypt('correct horse battery', extensions.gen_salt('bf', 5))";
    let hash: String = db.value(Sql::raw(hash)).await.unwrap();
    db.script(&ROWS.replace("{hash}", &hash)).await.unwrap();
    db.script("ANALYZE").await.unwrap();
    let door = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let files = format!("http://{}", door.local_addr().unwrap());
    let app = Axis::new(options! { routes: [
        get("/storage/v1/object/authenticated/Avatars/{*name}", async |Path(name): Path<String>, headers: HeaderMap| {
            assert_eq!(headers["authorization"], "Bearer service");
            if name.ends_with("a b.txt") { (ax1s_http::Status::OK, "hello") } else { (ax1s_http::Status::NOT_FOUND, "no") }
        }),
    ] });
    tokio::spawn(async move { app.serve(door).await.unwrap() });
    (db, format!("{to}?sslmode=disable"), files)
}

struct Project {
    app: Arc<App>,
    owner: Client,
    visitor: Client,
}

async fn project(name: &str) -> Project {
    let app = testing::app(name, parts::MIGRATIONS).await;
    let routes = parts::parts(&app).await.unwrap();
    let owner = Client::new(&app, routes.clone(), SECRET);
    let _ = app.router.set(Axis::new(testing::around(&app, routes)).ready().unwrap());
    app.work();
    Project { visitor: owner.with(PUBLISHABLE, None), app, owner }
}

const ALL: &str = "/studio/api/platform/imports";

impl Project {
    async fn count(&self, sql: &str) -> i64 {
        self.app.db.value(Sql::raw(sql)).await.unwrap()
    }

    async fn plan(&self, keys: &Value) -> Value {
        let made = self.owner.post(ALL, json!({"source": "supabase", "credentials": keys})).await;
        assert_eq!(made.status, 200, "{}", made.json());
        made.json()
    }

    async fn wait(&self, plan: &Value) -> Value {
        let path = format!("{ALL}/{}", plan["id"].as_str().unwrap());
        for _ in 0..600 {
            let now = self.owner.get(&path).await.json();
            if !matches!(now["state"].as_str(), Some("queued" | "running")) {
                return now;
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
        panic!("it did not end");
    }

    async fn go(&self, plan: &Value) -> Value {
        let path = format!("{ALL}/{}/start", plan["id"].as_str().unwrap());
        let begun = self.owner.post(&path, json!({})).await;
        assert_eq!(begun.status, 200, "{}", begun.json());
        self.wait(plan).await
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_whole_project() {
    let p = project("import_here").await;
    p.app
        .db
        .run(Sql::raw(
            "INSERT INTO auth.users (id, email, username) VALUES ('me', 'taken@example.com', 'me')",
        ))
        .await
        .unwrap();
    let (theirs, url, files) = supabase("import_there").await;
    let keys = json!({"database_url": url, "project_url": files, "service_role_key": "service", "schemas": ["public", "shop"]});
    let plan = p.plan(&keys).await;
    assert!(!plan.to_string().contains("service\""), "keys are not shown");
    assert_eq!(plan["plan"]["errors"], json!([]), "{plan:#}");
    let summary = &plan["summary"];
    assert_eq!(
        (&summary["tables"], &summary["users"], &summary["files"]),
        (&json!(5), &json!(3), &json!(2))
    );
    assert_eq!(p.count("SELECT count(*) FROM pb.tables").await, 0, "nothing is made yet");
    let about = |subject: &str| {
        plan["findings"].as_array().unwrap().iter().any(|f| f["subject"] == subject)
    };
    assert!(
        about("public.comments (list)") && about("public.latest") && about("public.is_admin()"),
        "{}",
        plan["findings"]
    );

    let done = p.go(&plan).await;
    assert_eq!((&done["state"], &done["can_resume"]), (&json!("done"), &json!(false)), "{done:#}");
    let warned = &done["results"]["definitions"]["warnings"];
    assert!(warned.is_null(), "{warned}");
    // every value is the same, in Postgres' own words
    let columns = "SELECT md5(string_agg(concat_ws('~', id, user_id, title, mood, open, price, tags, big, twice, created_at), '|' ORDER BY id)) FROM public.posts";
    let there: String = theirs.value(Sql::raw(columns)).await.unwrap();
    let here: String = p.app.db.value(Sql::raw(columns)).await.unwrap();
    assert_eq!((here, p.count("SELECT count(*) FROM posts").await), (there, 3002));
    assert_eq!(p.count("SELECT count(*) FROM shop_posts").await, 2);
    assert_eq!(p.count("SELECT count(*) FROM days").await, 2);
    assert_eq!(p.count("SELECT count(*) FROM likes WHERE id IS NOT NULL").await, 1);
    // links, indexes and counting go on
    assert_eq!(p.count("SELECT count(*) FROM pg_constraint WHERE contype = 'f' AND conrelid IN ('comments'::regclass, 'likes'::regclass)").await, 2);
    assert_eq!(
        p.count("SELECT count(*) FROM pg_indexes WHERE indexname = 'comments_post'").await,
        1
    );
    assert_eq!(p.count("SELECT count(*) FROM pg_constraint WHERE conname = 'short'").await, 1);
    let next = p.owner.post("/rest/v1/comments", json!({"bodyText": "new"})).await;
    assert_eq!(next.json()["id"], 3, "{}", next.json());

    // people sign in as before, with the same id
    let ada = json!({"email": "ada@example.com", "password": "correct horse battery"});
    let session = p.visitor.post("/auth/v1/token", ada).await;
    assert_eq!(session.status, 200, "{}", session.json());
    let ada = p.visitor.with(PUBLISHABLE, session.json()["access_token"].as_str());
    let me = ada.get("/auth/v1/user").await.json();
    assert!(me.to_string().contains(ADA), "{me}");
    let one = |what: &str| format!("SELECT count(*) FROM {what}");
    assert_eq!(
        p.count(&one("auth.identities WHERE provider = 'microsoft' AND subject = 'ms-1'")).await,
        1
    );
    assert_eq!(p.count(&one(&format!("auth.mfa_factors WHERE user_id = '{BOB}'"))).await, 1);
    assert_eq!(
        p.count(&one(&format!(
            "auth.users WHERE id = '{BOB}' AND blocked_at IS NOT NULL AND phone = '+15551234567'"
        )))
        .await,
        1
    );
    assert_eq!(p.count(&one(&format!("auth.users WHERE id = '{EVE}'"))).await, 0);
    assert!(
        done["results"]["users"]["warnings"][0].as_str().unwrap().starts_with("1 were left out")
    );

    // rules hold: hers and open ones, and an editor's role came along
    let seen = async |who: &Client, path: &str| {
        who.get(path).await.json()["data"].as_array().map_or(0, Vec::len)
    };
    assert_eq!(seen(&p.visitor, "/rest/v1/posts?per_page=5").await, 1);
    assert_eq!(seen(&ada, "/rest/v1/posts?per_page=5").await, 5, "an editor reads all");
    assert_eq!(seen(&ada, "/rest/v1/comments").await, 0, "what was not understood is closed");
    let made = ada.post("/rest/v1/posts", json!({"title": "mine"})).await;
    assert_eq!(
        (made.status.as_u16(), &made.json()["user_id"]),
        (201, &json!(ADA)),
        "{}",
        made.json()
    );
    let theirs = "/rest/v1/posts/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
    assert!(ada.ask("PATCH", theirs, json!({"title": "x"})).await.status.as_u16() >= 400);
    assert!(p.visitor.post("/rest/v1/posts", json!({"title": "x"})).await.status.as_u16() >= 400);

    // files too, for whom they were
    let result = &done["results"]["files"][0];
    assert_eq!(
        (&result["bucket"], &result["copied"], &result["failed"]),
        (&json!("avatars"), &json!(1), &json!(1)),
        "{result}"
    );
    let file = format!("/storage/v1/object/avatars/{ADA}/a%20b.txt");
    assert_eq!(ada.get(&file).await.body, b"hello");
    assert!(p.visitor.get(&file).await.status.as_u16() >= 400);

    // again: what is here is left alone, what is new comes
    let more = Db::connect(url.split('?').next().unwrap()).await.unwrap();
    more.run(Sql::raw(format!(
        "INSERT INTO public.posts (user_id, title) VALUES ('{BOB}', 'later')"
    )))
    .await
    .unwrap();
    let second = p.plan(&keys).await;
    let done = p.go(&second).await;
    assert_eq!(done["state"], "done", "{done:#}");
    let posts =
        done["results"]["data"].as_array().unwrap().iter().find(|t| t["table"] == "posts").unwrap();
    assert_eq!((&posts["copied"], &posts["read"]), (&json!(1), &json!(3003)), "{posts}");
    assert_eq!(p.count("SELECT count(*) FROM posts WHERE title = 'later'").await, 1);
}

#[tokio::test(flavor = "multi_thread")]
async fn what_is_in_the_way_is_said_first() {
    let p = project("import_blocked").await;
    let (_, url, _) = supabase("import_blocked_there").await;
    for (url, word) in [
        ("https://x.example", "looks like"),
        ("postgres://a:b@no.such.host.invalid/x", "no server"),
    ] {
        let said = p
            .owner
            .post(ALL, json!({"source": "supabase", "credentials": {"database_url": url}}))
            .await;
        assert!(
            said.status == 400 && said.json()["message"].as_str().unwrap().contains(word),
            "{}",
            said.json()
        );
    }
    let theirs = json!({"database_url": url, "schemas": ["auth"]});
    assert_eq!(
        p.owner.post(ALL, json!({"source": "supabase", "credentials": theirs})).await.status,
        400
    );
    assert!(p.visitor.get(ALL).await.status.as_u16() >= 400);

    p.app.db.run(Sql::raw("CREATE TABLE public.posts (id int)")).await.unwrap();
    let plan = p.plan(&json!({"database_url": url})).await;
    assert_eq!(plan["plan"]["errors"].as_array().unwrap().len(), 1, "{}", plan["plan"]);
    let path = format!("{ALL}/{}", plan["id"].as_str().unwrap());
    assert!(p.owner.post(&format!("{path}/start"), json!({})).await.status.as_u16() >= 400);
    assert_eq!(p.count("SELECT count(*) FROM pg_type WHERE typname = 'mood'").await, 0);
    assert_eq!(p.owner.ask("DELETE", &path, Value::Null).await.status, 200);
    assert_eq!(p.count("SELECT count(*) FROM studio.imports").await, 0);
}
