use crate::world::World;
use serde_json::{Value, json};

const ONE: &str = "export default () => ({ version: 1 })";

#[tokio::test(flavor = "multi_thread")]
async fn versions_come_and_go_back() {
    let world = World::new("versions").await;
    assert_eq!(world.function("app", ONE, json!({"description": "first"})).await["version"], 1);
    assert_eq!(
        world
            .admin
            .post("/functions/v1/manage/functions", json!({"name": "app", "source": ONE}))
            .await
            .status,
        409
    );
    for name in ["manage", "Upper", "a/b", ""] {
        assert_eq!(
            world
                .admin
                .post("/functions/v1/manage/functions", json!({"name": name, "source": ONE}))
                .await
                .status,
            400,
            "{name}"
        );
    }
    let at = "/functions/v1/manage/functions/app";
    assert_eq!(
        world.admin.ask("PATCH", at, json!({"source": ONE.replace('1', "2")})).await.json()["version"],
        2
    );
    assert_eq!(world.call("app", json!({})).await.1, json!({"version": 2}));
    // code that cannot be built changes nothing, and says where it is wrong
    let wrong = world
        .admin
        .ask("PATCH", at, json!({"source": "const a = 1;\nexport default () => { return a +; }"}))
        .await;
    assert_eq!(
        (
            wrong.status.as_u16(),
            wrong.json()["error"].as_str(),
            wrong.json()["details"][0]["line"].as_u64()
        ),
        (422, Some("build_failed"), Some(2)),
        "{}",
        wrong.json()
    );
    assert_eq!(
        world
            .admin
            .post("/functions/v1/manage/functions/check", json!({"source": "let a = ;"}))
            .await
            .json()["ok"],
        false
    );
    // settings by themselves are no new version
    assert_eq!(
        world.admin.ask("PATCH", at, json!({"timeout": 5, "access": ["editor"]})).await.json()["version"],
        2
    );
    assert_eq!(world.admin.ask("PATCH", at, json!({"timeout": 5000})).await.status, 400);
    assert_eq!(
        world.admin.post(&format!("{at}/versions/1/restore"), Value::Null).await.json()["version"],
        3
    );
    assert_eq!(world.call("app", json!({})).await.1, json!({"version": 1}));
    let versions = world.admin.get(&format!("{at}/versions")).await.json();
    assert_eq!(
        versions["data"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| (v["version"].as_i64().unwrap(), v["live"].as_bool().unwrap()))
            .collect::<Vec<_>>(),
        [(3, true), (2, false), (1, false)]
    );
    assert_eq!(world.number("SELECT count(*) FROM pb.audit WHERE target = 'app'").await, 4);
    assert_eq!(world.admin.ask("DELETE", at, Value::Null).await.status, 204);
    assert_eq!(world.call("app", json!({})).await.0, 404);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_function_reads_no_files_of_the_server() {
    let world = World::new("files").await;
    let secret = world.app.settings.data.join("secret.json");
    std::fs::write(&secret, r#"{"password": "hunter2"}"#).unwrap();
    for path in [secret.to_str().unwrap(), "../../secret.json", "./secret.json"] {
        let said = world
            .admin
            .post(
                "/functions/v1/manage/functions/check",
                json!({"source": format!("import x from {path:?}; export default () => x")}),
            )
            .await;
        assert_eq!(said.json()["ok"], false, "{path}");
        assert!(!String::from_utf8_lossy(&said.body).contains("hunter2"));
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn two_deploys_at_once_are_two_versions() {
    let world = World::new("deploys").await;
    world.function("app", ONE, json!({})).await;
    let deploys = (2..6).map(|n| {
        let admin = world.admin.clone();
        async move {
            admin
                .ask(
                    "PATCH",
                    "/functions/v1/manage/functions/app",
                    json!({"source": ONE.replace('1', &n.to_string())}),
                )
                .await
                .status
                .as_u16()
        }
    });
    assert_eq!(futures::future::join_all(deploys).await, [200; 4]);
    assert_eq!(world.number("SELECT count(*) FROM fn.versions").await, 5);
}

#[tokio::test(flavor = "multi_thread")]
async fn trying_it_runs_as_someone_with_code_that_is_not_deployed() {
    let world = World::new("try").await;
    world.function("app", ONE, json!({"access": ["editor"]})).await;
    let at = "/functions/v1/manage/functions/app/try";
    let tried = world.admin.post(at, json!({"method": "POST", "path": "/a?b=1", "headers": {}, "body": {"n": 1}, "as_user": "u1", "source": "export default async (r: Request, c: any) => { console.log('n', (await r.json()).n); return [c.user.id, c.user.hasRole('editor'), c.path] }"})).await.json();
    assert_eq!(
        (tried["status"].as_u64(), tried["body"].as_str(), &tried["logs"][0]["message"]),
        (Some(200), Some(r#"["u1",true,"/a"]"#), &json!("n 1")),
        "{tried}"
    );
    assert_eq!(world.admin.post(at, json!({"as_user": "nobody"})).await.status, 404);
    assert_eq!(world.call("app", json!({})).await.1, json!({"version": 1}));
}

/// Goes to registry.npmjs.org.
#[tokio::test(flavor = "multi_thread")]
async fn packages_come_from_npm_and_stay_the_same() {
    let world = World::new("npm").await;
    let source = "import { z } from 'zod'; import ms from 'ms'; import { Buffer } from 'node:buffer'; export default () => ({ ok: z.string().email().safeParse('a@b.co').success, ms: ms('2 days'), b: Buffer.from('hi').toString('base64') })";
    let made =
        world.function("app", source, json!({"packages": {"ms": "2.1.2", "zod": "3.23.8"}})).await;
    assert_eq!(made["packages"], json!({"ms": "2.1.2", "zod": "3.23.8"}));
    assert_eq!(
        world.call("app", json!({})).await.1,
        json!({"ok": true, "ms": 172_800_000, "b": "aGk="})
    );
    // the next deploy keeps the versions, though npm has newer ones
    let again = world
        .admin
        .ask(
            "PATCH",
            "/functions/v1/manage/functions/app",
            json!({"source": format!("{source}\n// more")}),
        )
        .await
        .json();
    assert_eq!((again["version"].as_i64(), &again["packages"]["ms"]), (Some(2), &json!("2.1.2")));
    let none = world.admin.post("/functions/v1/manage/functions/check", json!({"source": "import x from 'surely-there-is-no-such-package-pb'; export default x"})).await.json();
    assert!(
        none["errors"][0]["message"].as_str().unwrap().contains("There is no package called"),
        "{none}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_function_of_several_files() {
    let world = World::new("several_files").await;
    let main = r#"import { greet } from "./lib/greet"; export default () => ({ said: greet() })"#;
    let files = json!({
        "lib/greet.ts": "import word from './word.json'; export const greet = (): string => word.hello;",
        "lib/word.json": r#"{ "hello": "hi" }"#,
    });
    let made = world.function("app", main, json!({"files": files})).await;
    assert_eq!(made["files"], files);
    assert_eq!(world.call("app", json!({})).await.1, json!({"said": "hi"}));
    let at = "/functions/v1/manage/functions/app";
    // only the main file sent: the others stay
    let again = world.admin.ask("PATCH", at, json!({"source": main.replace("said", "word")})).await;
    assert_eq!(again.json()["files"], files);
    assert_eq!(world.call("app", json!({})).await.1, json!({"word": "hi"}));
    // the files sent replace all of them
    let changed = json!({"lib/greet.ts": "export const greet = () => 'hello';"});
    assert_eq!(
        world.admin.ask("PATCH", at, json!({"files": changed})).await.json()["files"],
        changed
    );
    assert_eq!(world.call("app", json!({})).await.1, json!({"word": "hello"}));
    // going back brings the files back
    let restored = world.admin.post(&format!("{at}/versions/1/restore"), Value::Null).await;
    assert_eq!(restored.json()["files"], files);
    assert_eq!(world.call("app", json!({})).await.1, json!({"said": "hi"}));
    // a mistake says which file and line
    let wrong = world
        .admin
        .ask(
            "PATCH",
            at,
            json!({"files": {"lib/greet.ts": "const a = 1;\nexport const greet = ( => a;"}}),
        )
        .await
        .json();
    assert_eq!(
        (wrong["details"][0]["file"].as_str(), wrong["details"][0]["line"].as_u64()),
        (Some("lib/greet.ts"), Some(2)),
        "{wrong}"
    );
    // nothing outside the function: not by name, and not by import
    for body in [
        json!({"files": {"../out.ts": "export {}"}}),
        json!({"source": "import x from '/etc/hosts'; export default () => x", "files": {}}),
        json!({"source": "import x from './missing'; export default () => x", "files": {}}),
    ] {
        assert_eq!(world.admin.ask("PATCH", at, body.clone()).await.status, 422, "{body}");
    }
    assert_eq!(world.call("app", json!({})).await.1, json!({"said": "hi"}));
    let checked = world
        .admin
        .post("/functions/v1/manage/functions/check", json!({"source": main, "files": files}))
        .await
        .json();
    assert_eq!(checked["ok"], true, "{checked}");
}
