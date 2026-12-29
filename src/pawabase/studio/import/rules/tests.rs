//! What policies of real projects come to.
use super::{Found, Place, Policy, convert::Convert, rule, tree};
use crate::engine::policy::Cond;
use serde_json::{Value, json};

fn said(sql: &str) -> (Value, bool) {
    let mut convert = Convert::default();
    let policy = tree::read(sql).map_or(json!(false), |sql| convert.when(&sql, true));
    Cond::read(&policy).unwrap_or_else(|error| panic!("{sql}: {policy}: {error}"));
    (policy, convert.problems.is_empty())
}

#[test]
fn says_the_same() {
    let user = "$auth.user_id";
    for (sql, policy) in [
        ("true", json!(true)),
        ("(auth.uid() = user_id)", json!({"owner": "user_id"})),
        ("(( SELECT auth.uid() AS uid) = user_id)", json!({"owner": "user_id"})),
        ("((user_id)::text = (auth.uid())::text)", json!({"owner": "user_id"})),
        ("(auth.uid() IS NOT NULL)", json!({"authenticated": true})),
        ("(auth.role() = 'authenticated'::text)", json!({"authenticated": true})),
        ("(status = 'live'::public.state)", json!({"eq": ["$record.status", "live"]})),
        ("(NOT private)", json!({"eq": ["$record.private", false]})),
        ("(price > '-3'::integer)", json!({"gt": ["$record.price", -3]})),
        ("(name = '$x'::text)", json!({"eq": ["$record.name", "$$x"]})),
        ("(publish_at <= now())", json!({"lte": ["$record.publish_at", "$now"]})),
        ("(deleted_at IS NULL)", json!({"not": {"exists": "$record.deleted_at"}})),
        ("(kind = ANY (ARRAY['a'::text, 'b'::text]))", json!({"in": ["$record.kind", ["a", "b"]]})),
        ("(title ~~ 'x%'::text)", json!({"starts_with": ["$record.title", "x"]})),
        (
            "(auth.uid() = ANY (members))",
            json!({"all": [{"authenticated": true}, {"contains": ["$record.members", user]}]}),
        ),
        (
            "(((auth.jwt() -> 'app_metadata'::text) ->> 'role'::text) = 'admin'::text)",
            json!({"role": "admin"}),
        ),
        (
            "(open OR (auth.uid() = \"ownerId\"))",
            json!({"any": [{"eq": ["$record.open", true]}, {"owner": "ownerId"}]}),
        ),
        (
            "(at > '2024-01-01 00:00:00+00'::timestamp with time zone)",
            json!({"gt": ["$record.at", "2024-01-01 00:00:00+00"]}),
        ),
    ] {
        assert_eq!(said(sql), (policy, true), "{sql}");
    }
}

#[test]
fn what_is_not_understood_gives_nothing() {
    for sql in [
        "(EXISTS ( SELECT 1 FROM public.members m WHERE (m.user_id = auth.uid())))",
        "(NOT (EXISTS ( SELECT 1 FROM public.bans b WHERE (b.user_id = auth.uid()))))",
        "(NOT public.is_banned(auth.uid()))",
        "public.is_admin()",
        "(team_id IN ( SELECT m.team_id FROM public.members m))",
        "(NOT (team_id IN ( SELECT m.team_id FROM public.members m)))",
        "CASE WHEN open THEN true ELSE false END",
        "(name = E'a\\'b')",
        "(user_id IS DISTINCT FROM auth.uid())",
        "(NOT (auth.role() = 'postgres'::text))",
        "(NOT (((auth.jwt() -> 'app_metadata'::text) ->> 'role'::text) = 'x'::text))",
        "(title ~~ '%a_b%'::text)",
        "((code)::character varying(1) = 'a'::text)",
        "(a = 1) garbage",
        "((made_at)::date = '2024-01-01'::date)",
        "(NOT (kind = ANY (ARRAY['a'::text, NULL::text])))",
        "(owner_id = NULL::uuid)",
        "(NOT (owner_id = NULL::uuid))",
        "",
    ] {
        assert_eq!(said(sql).0, json!(false), "{sql}");
    }
    // only the part that is not understood is left out
    let (policy, exact) = said("((auth.uid() = user_id) OR public.is_admin())");
    assert_eq!((policy, exact), (json!({"owner": "user_id"}), false));
    let (policy, _) = said("((auth.uid() = user_id) AND (NOT public.banned()))");
    assert_eq!(policy, json!(false));
}

/// "Not equal" is not so for an empty field, in SQL and here.
#[test]
fn turned_around_it_is_not_looser() {
    assert_eq!(
        said("(NOT (status = 'secret'::text))").0,
        json!({"ne": ["$record.status", "secret"]})
    );
    assert_eq!(
        said("(NOT ((a = 1) AND (b < 2)))").0,
        json!({"any": [{"ne": ["$record.a", 1]}, {"gte": ["$record.b", 2]}]})
    );
    assert_eq!(
        said("(NOT (kind = ANY (ARRAY['a'::text])))").0,
        json!({"all": [{"exists": "$record.kind"}, {"not": {"in": ["$record.kind", ["a"]]}}]})
    );
}

fn policy(command: &str, permissive: bool, role: &str, using: &str, check: &str) -> Policy {
    let some = |text: &str| (!text.is_empty()).then(|| text.to_owned());
    Policy {
        name: "p".into(),
        command: command.into(),
        permissive,
        roles: vec![role.into()],
        using: some(using),
        check: some(check),
    }
}

#[test]
fn policies_together() {
    let table = [
        policy("r", true, "public", "open", ""),
        policy("*", true, "authenticated", "(auth.uid() = user_id)", ""),
        policy("w", false, "public", "(NOT locked)", ""),
    ];
    let mut found = Found::default();
    let mut of = |operation| rule(&table, operation, Place::default(), &mut found).policy;
    let mine = json!({"all": [{"authenticated": true}, {"owner": "user_id"}]});
    let read = json!({"any": [{"eq": ["$record.open", true]}, mine]});
    assert_eq!(of("r"), read);
    assert_eq!(of("a"), mine);
    assert_eq!(
        of("w"),
        json!({"all": [{"authenticated": true}, {"owner": "user_id"}, {"eq": ["$record.locked", false]}, read]})
    );
    assert!(found.owners.contains(&"user_id".to_owned()));
    // no policy, or only one that takes away: nobody
    let none = rule(&table[2..], "w", Place::default(), &mut found);
    assert_eq!(none.policy, json!(false));
}

#[test]
fn files() {
    let using =
        "((bucket_id = 'avatars'::text) AND ((storage.foldername(name))[1] = (auth.uid())::text))";
    let table = [
        policy("a", true, "authenticated", "", using),
        policy("r", true, "public", "(bucket_id = 'avatars'::text)", ""),
        policy("r", true, "public", "(bucket_id = 'other'::text)", ""),
    ];
    let mut found = Found::default();
    let mut of = |operation, bucket| {
        rule(&table, operation, Place { bucket: Some(bucket) }, &mut found).policy
    };
    assert_eq!(of("r", "avatars"), json!(true));
    assert_eq!(of("r", "third"), json!(false));
    assert_eq!(of("a", "avatars"), json!({"all": [{"authenticated": true}, {"owner": "folder"}]}));
    assert_eq!(of("a", "other"), json!(false));
}
