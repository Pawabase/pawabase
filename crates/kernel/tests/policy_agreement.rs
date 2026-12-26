//! The two ways a policy is decided must agree: about every row, whatever the policy, the caller
//! and what is missing.
//!
//! Policies, callers and rows are made at random. Each policy is asked about every row twice: by
//! `Cond::evaluate`, and by Postgres with what `Cond::to_sql` made of it. A difference between the
//! two is a hole: one of them lets someone see what the other would not.

use kernel::{
    Caller, Credential, Org,
    caller::policy_context,
    catalog::Catalog,
    policy::{Cond, Params, Policies, Where},
    testing,
};
use pawabase_kernel as kernel;
use rand::{Rng, SeedableRng, rngs::StdRng, seq::IndexedRandom};
use serde_json::{Value, json};

const TABLE: &str = r#"CREATE TABLE things (id bigint PRIMARY KEY, owner_id text, team int, status text, tags text[], scores int[], meta jsonb, open boolean, price numeric, made timestamptz, key uuid, other text);"#;
const U1: &str = "0b6f1c1e-6f43-4a0c-9d5a-5a1f0f6f0a01";

fn rows(rng: &mut StdRng) -> Vec<Value> {
    let texts = [
        json!(null),
        json!(""),
        json!("u1"),
        json!("u2"),
        json!("7"),
        json!("draft"),
        json!("a%b_c"),
        json!("Draft"),
        json!(U1),
        json!("posts:read"),
    ];
    let ints = [json!(null), json!(0), json!(1), json!(7), json!(-3)];
    let metas = [
        json!(null),
        json!({}),
        json!({"plan": "pro", "n": 7, "tags": ["u1", 7]}),
        json!({"plan": "7", "n": 1.5, "deep": {"x": true}}),
        json!(["u1", "u2"]),
        json!([7]),
        json!("draft"),
        json!({"plan": null}),
        json!(0),
        json!(false),
    ];
    let mut pick = |from: &[Value]| from.choose(rng).unwrap().clone();
    (0..120).map(|id| json!({
        "id": id, "owner_id": pick(&texts), "team": pick(&ints), "status": pick(&texts), "other": pick(&texts),
        "tags": pick(&[json!(null), json!([]), json!(["u1"]), json!(["draft", "u2"]), json!(["7"])]), "scores": pick(&[json!(null), json!([]), json!([7]), json!([1, 0])]),
        "meta": pick(&metas), "open": pick(&[json!(null), json!(true), json!(false)]), "price": pick(&[json!(null), json!(0), json!(1.5), json!(7)]),
        "made": pick(&[json!(null), json!("2020-01-01T00:00:00+00:00"), json!("2099-01-01T00:00:00+00:00")]), "key": pick(&[json!(null), json!(U1)]),
    })).collect()
}
fn operand(rng: &mut StdRng, record: bool) -> Value {
    let record_side = [
        "$record.owner_id",
        "$record.team",
        "$record.status",
        "$record.tags",
        "$record.scores",
        "$record.meta",
        "$record.meta.plan",
        "$record.meta.n",
        "$record.meta.tags",
        "$record.open",
        "$record.price",
        "$record.made",
        "$record.key",
        "$record.id",
    ];
    let known = [
        json!("$auth.user_id"),
        json!("$auth.org_id"),
        json!("$auth.roles"),
        json!("$auth.permissions"),
        json!("$auth.claims.team"),
        json!("$auth.claims.missing"),
        json!("$input.status"),
        json!("$now"),
        json!(null),
        json!(""),
        json!("u1"),
        json!("7"),
        json!(7),
        json!(0),
        json!(1.5),
        json!(true),
        json!(false),
        json!("draft"),
        json!("%"),
        json!(["u1", 7, null]),
        json!(["draft"]),
        json!([]),
        json!("2020-01-01T00:00:00Z"),
        json!(U1),
        json!("$$x"),
    ];
    if record {
        json!(record_side.choose(rng).unwrap())
    } else {
        known.choose(rng).unwrap().clone()
    }
}
fn condition(rng: &mut StdRng, depth: u32) -> Value {
    if depth > 0 && rng.random_bool(0.5) {
        return match rng.random_range(0..3) {
            0 => json!({"not": condition(rng, depth - 1)}),
            n => {
                let list: Vec<Value> = (0..rng.random_range(0..4))
                    .map(|_| condition(rng, depth - 1))
                    .collect();
                json!({if n == 1 { "all" } else { "any" }: list})
            }
        };
    }
    match rng.random_range(0..14) {
        0 => json!({"exists": operand(rng, true)}),
        1 => json!({"truthy": operand(rng, true)}),
        2 => json!({"empty": operand(rng, true)}),
        3 => ["public", "authenticated", "service", "owner", "mine"]
            .choose(rng)
            .map(|n| json!(n))
            .unwrap(),
        4 => {
            let pattern = *["^dr", "7$", "[a-z]+%", "(?i)DRAFT", "^$"]
                .choose(rng)
                .unwrap();
            json!({"matches": [operand(rng, true), pattern]})
        }
        5 => json!({"grants": ["$auth.permissions", operand(rng, true)]}),
        6 => {
            let op = *["eq", "ne", "gt", "lte"].choose(rng).unwrap();
            let left = *["$record.owner_id", "$record.team", "$record.price"]
                .choose(rng)
                .unwrap();
            let right = *[
                "$record.other",
                "$record.status",
                "$record.id",
                "$record.team",
            ]
            .choose(rng)
            .unwrap();
            json!({op: [left, right]})
        }
        _ => {
            let op = *[
                "eq",
                "ne",
                "gt",
                "gte",
                "lt",
                "lte",
                "in",
                "not_in",
                "contains",
                "starts_with",
                "ends_with",
            ]
            .choose(rng)
            .unwrap();
            let left = rng.random_bool(0.75);
            json!({op: [operand(rng, left), operand(rng, !left)]})
        }
    }
}
fn callers() -> Vec<Option<Caller>> {
    let base = Caller {
        kind: "user".into(),
        id: "u1".into(),
        roles: vec!["draft".into(), "editor".into()],
        permissions: vec!["posts:*".into(), "u?".into(), "a%b_c".into()],
        aal: "aal1".into(),
        ..Default::default()
    };
    vec![
        None,
        Some(base.clone()),
        Some(Caller {
            id: "7".into(),
            permissions: vec!["*".into()],
            org: Some(Org {
                id: "7".into(),
                slug: "x".into(),
                role: "admin".into(),
                ..Default::default()
            }),
            claims: json!({"team": 7}).as_object().unwrap().clone(),
            ..base.clone()
        }),
        Some(Caller {
            id: U1.to_uppercase(),
            ..base
        }),
    ]
}

macro_rules! agree { ($($name:ident $seed:literal)*) => { $(#[tokio::test] async fn $name() { sql_and_memory_agree(stringify!($name), $seed).await; })* } }
agree! { agree_1 1 agree_2 2 agree_3 3 agree_4 4 agree_5 5 agree_6 6 }
async fn sql_and_memory_agree(name: &str, seed: u64) {
    let app = testing::app(&format!("test_policy_{name}"), &[]).await;
    let client = app.db().await.unwrap();
    client.batch_execute(TABLE).await.unwrap();
    let mut rng = StdRng::seed_from_u64(seed);
    client
        .execute(
            "INSERT INTO things SELECT * FROM jsonb_populate_recordset(null::things, $1)",
            &[&json!(rows(&mut rng))],
        )
        .await
        .unwrap();
    let rows: Vec<Value> = client
        .query("SELECT to_jsonb(t) FROM things t ORDER BY id", &[])
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    let catalog = Catalog::load(&client).await.unwrap();
    let policies = Policies::from([(
        "mine".to_owned(),
        Cond::read(&json!({"any": [{"owner": true}, {"eq": ["$record.status", "public"]}]}))
            .unwrap(),
    )]);
    let (mut decided, mut some) = (0, 0);
    for n in 0..1000 {
        let written = condition(&mut rng, 3);
        let Ok(cond) = Cond::read(&written) else {
            continue;
        };
        for caller in callers() {
            let mut ctx = policy_context(
                caller.as_ref(),
                &Credential::Publishable { id: "k".into() },
                json!({}),
                &json!({}),
            );
            ctx["input"] = json!({"status": "draft"});
            let mut params = Params::default();
            let made = cond.to_sql(&ctx, &policies, &catalog.tables["things"], "t", &mut params);
            let Ok(made) = made else { continue }; // two fields that cannot be compared: refused, never guessed
            let seen: Vec<i64> = match &made {
                Where::All => rows.iter().map(|r| r["id"].as_i64().unwrap()).collect(),
                Where::None => vec![],
                Where::If(sql) => {
                    some += 1;
                    client
                        .query(
                            &format!("SELECT id FROM things t WHERE {sql} ORDER BY id"),
                            &params.refs(),
                        )
                        .await
                        .unwrap_or_else(|e| panic!("{written}\n{sql}\n{params:?}\n{e:?}"))
                        .iter()
                        .map(|r| r.get(0))
                        .collect()
                }
            };
            let wanted: Vec<i64> = rows
                .iter()
                .filter(|r| {
                    let mut c = ctx.clone();
                    c["record"] = (*r).clone();
                    cond.evaluate(&c, &policies).unwrap()
                })
                .map(|r| r["id"].as_i64().unwrap())
                .collect();
            if seen != wanted {
                let id = seen
                    .iter()
                    .find(|i| !wanted.contains(i))
                    .or(wanted.iter().find(|i| !seen.contains(i)))
                    .unwrap();
                panic!(
                    "policy {n}: {written}\nauth: {}\nsql: {made:?}\n{params:?}\nthe query and memory differ about {}\nquery says {}",
                    ctx["auth"],
                    rows[*id as usize],
                    seen.contains(id)
                );
            }
            decided += 1;
        }
    }
    assert!(
        decided > 2_500 && some > 1_000,
        "{decided} decided, {some} by a query"
    );
}

#[test]
fn what_is_missing_never_matches() {
    let none = Policies::new();
    let yes = |cond: Value, record: Value| {
        let mut ctx = policy_context(None, &Credential::None, json!({}), &json!({}));
        ctx["record"] = record;
        Cond::read(&cond).unwrap().evaluate(&ctx, &none).unwrap()
    };
    assert!(
        !yes(
            json!({"eq": ["$record.owner_id", "$auth.user_id"]}),
            json!({"owner_id": null})
        ),
        "nobody owns what nobody owns"
    );
    assert!(!yes(json!({"org": true}), json!({"org_id": null})));
    assert!(
        yes(
            json!({"eq": ["$record.gone_at", null]}),
            json!({"gone_at": null})
        ),
        "a written null finds nulls"
    );
    assert!(!yes(json!("service"), json!({})));
}
#[test]
fn a_wrong_policy_is_refused() {
    for bad in [
        json!({}),
        json!({"eq": [1]}),
        json!({"all": {}}),
        json!({"nope": 1}),
        json!({"eq": ["$secret.x", 1]}),
        json!({"matches": ["$record.a", "("]}),
        json!({"matches": ["$record.a", "$auth.user_id"]}),
        json!(null),
        json!({"role": []}),
        json!({"authenticated": "false"}),
    ] {
        assert!(Cond::read(&bad).is_err(), "{bad}");
    }
    let circle = Policies::from([
        ("a".to_owned(), Cond::read(&json!("b")).unwrap()),
        ("b".to_owned(), Cond::read(&json!({"not": "a"})).unwrap()),
    ]);
    assert!(
        Cond::read(&json!("a"))
            .unwrap()
            .evaluate(&json!({}), &circle)
            .is_err()
    );
}
/// Cases for `docs/old-engine.py`, which asks the Python engine that came before the same questions.
#[test]
#[ignore = "writes a file for docs/old-engine.py"]
fn cases_for_the_old_engine() {
    let mut rng = StdRng::seed_from_u64(99);
    let rows = rows(&mut rng);
    let mut out = String::new();
    for _ in 0..4000 {
        let written = condition(&mut rng, 3);
        let Ok(cond) = Cond::read(&written) else {
            continue;
        };
        for caller in callers() {
            let mut ctx = policy_context(
                caller.as_ref(),
                &Credential::Publishable { id: "k".into() },
                json!({}),
                &json!({}),
            );
            ctx["input"] = json!({"status": "draft"});
            ctx["record"] = rows.choose(&mut rng).unwrap().clone();
            let policies = Policies::from([(
                "mine".to_owned(),
                Cond::read(
                    &json!({"any": [{"owner": true}, {"eq": ["$record.status", "public"]}]}),
                )
                .unwrap(),
            )]);
            out += &format!(
                "{}\n",
                json!({"condition": written, "context": ctx, "allowed": cond.evaluate(&ctx, &policies).unwrap()})
            );
        }
    }
    std::fs::write(
        std::env::var("CASES").expect("CASES: where to write them"),
        out,
    )
    .unwrap();
}
