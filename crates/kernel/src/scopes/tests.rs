//! Which requests a scope covers, and which scopes a key can have.

use super::{allows, check};

#[test]
fn a_scope_covers_its_own_addresses_and_no_others() {
    let cases = [
        ("data:read", "GET", "/rest/v1/orders", true),
        ("data:read", "POST", "/rest/v1/orders", false),
        ("data:*", "GET", "/rest/v1/manage/tables", false),
        (
            "resources:read",
            "GET",
            "/rest/v1/manage/tables/orders",
            true,
        ),
        ("users:read", "GET", "/auth/v1/manage/usersx", false),
        ("auth:*", "GET", "/auth/v1/manage/users", false),
        ("admin:*", "DELETE", "/control/v1/keys/1", true),
        ("admin:*", "GET", "/rest/v1/orders", false),
        ("*", "DELETE", "/rest/v1/orders", true),
        ("data:read", "POST", "/functions/v1/hello", true),
        ("data:read", "GET", "/functions/v1/manage/values", false),
        ("monitoring:read", "GET", "/control/v1/logs", true),
        ("monitoring:read", "GET", "/control/v1/keys", false),
    ];
    for (scope, method, path, expected) in cases {
        assert_eq!(
            allows(&[scope.to_owned()], method, path),
            expected,
            "{scope} {method} {path}"
        );
    }
}

#[test]
fn only_a_secret_key_can_manage_the_project() {
    assert!(check(&["users:read".into()], false).is_err());
    assert!(check(&["users:read".into()], true).is_ok());
}

#[test]
fn a_scope_that_does_not_exist_is_refused() {
    assert!(check(&["nope:read".into()], true).is_err());
}
