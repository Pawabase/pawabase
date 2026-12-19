"""The pieces of a move that need no server: rule conversion, ids and old password formats."""

from __future__ import annotations

import hashlib

import pytest

from nesto.control.importer import keys, passwords
from nesto.control.importer import rules_appwrite as ra
from nesto.control.importer.rules_sql import (
    Context,
    PgPolicy,
    convert_expression,
    table_rules,
)
from nesto.platform.ids import is_ulid


@pytest.mark.parametrize(
    ("sql", "condition"),
    [
        ("auth.uid() = user_id", {"owner": "user_id"}),
        ("(auth.jwt() ->> 'sub')::uuid = user_id", {"owner": "user_id"}),
        ("auth.role() = 'authenticated'", {"authenticated": True}),
        ("auth.role() = 'anon'", {"authenticated": False}),
        ("(auth.jwt() -> 'app_metadata' ->> 'role') = 'admin'", {"role": "admin"}),
        ("deleted_at IS NULL", {"not": {"exists": "$record.deleted_at"}}),
        (
            "auth.uid() = ANY (members)",
            {"all": [{"authenticated": True}, {"contains": ["$record.members", "$auth.user_id"]}]},
        ),
        (
            "auth.jwt() ->> 'email' = owner_email",
            {"all": [{"authenticated": True}, {"eq": ["$record.owner_email", "$auth.email"]}]},
        ),
        (
            "published AND auth.uid() = user_id",
            {"all": [{"eq": ["$record.published", True]}, {"owner": "user_id"}]},
        ),
    ],
)
def test_sql_conditions_convert_exactly(sql, condition):
    converted = convert_expression(sql, Context())
    assert converted.exact, converted.problems
    assert converted.condition == condition


@pytest.mark.parametrize(
    "sql", ["is_admin(id)", "NOT is_admin(id)", "id IN (SELECT post_id FROM grants)"]
)
def test_what_cant_be_read_only_ever_narrows_access(sql):
    converted = convert_expression(sql, Context())
    assert not converted.exact and converted.problems
    assert converted.condition is False


def test_an_unreadable_part_of_an_or_drops_just_that_branch():
    converted = convert_expression("auth.uid() = user_id OR is_admin(auth.uid())", Context())
    assert not converted.exact
    assert converted.condition == {"owner": "user_id"}


def test_storage_folder_policy_reads_the_object_path():
    converted = convert_expression(
        "bucket_id = 'avatars' AND auth.uid()::text = (storage.foldername(name))[1]",
        Context(storage=True, known={"bucket_id": "avatars"}),
    )
    assert converted.exact
    assert converted.condition == {
        "all": [{"authenticated": True}, {"eq": ["$object.segments.0", "$auth.user_id"]}]
    }
    other = convert_expression(
        "bucket_id = 'docs'", Context(storage=True, known={"bucket_id": "avatars"})
    )
    assert other.condition is False


def test_table_rules_combine_policies_roles_and_grants():
    tr = table_rules(
        [
            PgPolicy("read", "SELECT", True, ["public"], "true", None),
            PgPolicy("write own", "INSERT", True, ["authenticated"], None, "auth.uid() = user_id"),
            PgPolicy("hide deleted", "SELECT", False, ["public"], "not deleted", None),
        ],
        rls_enabled=True,
        grants={"anon": {"SELECT"}, "authenticated": {"SELECT", "INSERT"}},
        owner_field="user_id",
    )
    hidden = {"not": {"eq": ["$record.deleted", True]}}
    assert tr.rules["list"].condition == hidden and tr.rules["get"].condition == hidden
    assert tr.rules["create"].condition == {
        "authenticated": True
    }  # owner is filled in from the caller
    assert tr.rules["update"].condition is False and tr.rules["delete"].condition is False
    assert "user_id" in tr.user_columns


def test_without_rls_grants_decide():
    rules = table_rules(
        [], rls_enabled=False, grants={"anon": set(), "authenticated": {"SELECT"}}
    ).rules
    assert rules["list"].condition == {"authenticated": True}
    assert rules["create"].condition is False


def directory() -> ra.Directory:
    d = ra.Directory(user_id=lambda old: f"U-{old}")
    d.teams["t1"] = "Editors"
    d.memberships["m1"] = "bob"
    return d


def test_appwrite_roles_become_conditions():
    d = directory()
    assert ra.role_condition("any", d).condition is True
    assert ra.role_condition("users", d).condition == {"authenticated": True}
    assert ra.role_condition("guests", d).condition == {"authenticated": False}
    assert ra.role_condition("team:t1", d).condition == {"role": "team_editors"}
    assert ra.role_condition("team:t1/owner", d).condition == {"role": "team_editors_owner"}
    assert ra.role_condition("label:vip", d).condition == {"role": "vip"}
    user = ra.role_condition("user:ada", d).condition
    assert "U-ada" in str(user)
    assert "U-bob" in str(ra.role_condition("member:m1", d).condition)
    assert {"team_editors", "team_editors_owner", "vip"} <= set(d.roles)


def test_per_document_permissions_become_lists():
    lists = ra.acl_lists(['read("user:ada")', 'read("team:t1")', 'update("any")'], directory())
    assert lists["acl_read"] == ["U-ada", "role:team_editors"]
    assert lists["acl_update"] == ["any"]
    assert lists["acl_delete"] == []


def test_mapped_ids_are_stable_ordered_ulids():
    a, b = keys.mapped_id("dev", "posts", 1), keys.mapped_id("dev", "posts", 2)
    assert is_ulid(a) and is_ulid(b) and a < b
    assert keys.mapped_id("dev", "posts", "x") == keys.mapped_id("dev", "posts", "x")
    assert keys.mapped_id("dev", "posts", "x") != keys.mapped_id("prod", "posts", "x")
    assert keys.user_id("dev", "ada") == keys.mapped_id("dev", "users", "ada")


def test_md5_and_sha_hashes_check_and_ask_for_an_upgrade():
    stored, _ = passwords.from_appwrite({"password": hashlib.md5(b"pw").hexdigest(), "hash": "md5"})  # noqa: S324
    assert passwords.needs_upgrade(stored)
    assert passwords.verify("pw", stored) and not passwords.verify("nope", stored)
    sha, _ = passwords.from_appwrite(
        {
            "password": hashlib.sha256(b"pw").hexdigest(),
            "hash": "sha",
            "hashOptions": {"version": "sha256"},
        }
    )
    assert passwords.verify("pw", sha)


def test_bcrypt_is_kept_as_it_is():
    stored, _ = passwords.from_appwrite(
        {
            "password": "$2y$10$abcdefghijklmnopqrstuuJ7zCJ9OH5e1nWgUmpUvZ6oPuQ.SRoG",
            "hash": "bcrypt",
        }
    )
    assert stored.startswith("$2") and not passwords.needs_upgrade(stored)


def test_firebase_scrypt_public_vector():
    # Firebase's published test values (firebase/scrypt README).
    options = {
        "signerKey": "jxspr8Ki0RYycVU8zykbdLGjFQ3McFUH0uiiTvC8pVMXAn210wjLNmdZJzxUECKbm0QsEmYUSDzZvpjeJ9WmXA==",
        "saltSeparator": "Bw==",
        "rounds": 8,
        "memoryCost": 14,
    }
    salt = "42xEC+ixf3L2lw=="
    expected = (
        "lSrfV15cpx95/sZS2W9c9Kp6i/LVgQNDNC/qzrCnh1SAyZvqmZqAjTdn3aoItz+VHjoZilo78198JAdRuid5lQ=="
    )
    stored = passwords.encode("scryptMod", expected, {**options, "salt": salt})
    assert passwords.verify("user1password", stored)
    assert not passwords.verify("user2password", stored)
