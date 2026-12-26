"""Pawabase as code (.pwa): plan, deploy, history, and who may."""

import pytest
from gatekit import scopes

from control.control.code import project
from tests.control.conftest import ServiceError

ENV = "/platform/v1/envs/development"
CODE = f"{ENV}/code"

TABLES = """
resource orders {
    fields {
        total   integer  required
        status  string   required  default="pending"  enum=["pending", "paid"]
    }
}
"""

RULES = """
# People who work here.
policy staff {
    condition: role("staff")
}

bucket receipts {
    read_policy: "staff"
}
"""

# ── plan and deploy ─────────────────────────────────────────────────────


async def pull(api):
    return await api.studio.get(CODE)


async def plan(api, files):
    return await api.studio.post(f"{CODE}/plan", json={"files": files})


async def deploy(api, files, **extra):
    return await api.studio.post("/studio/v1/manage/code/deploy", json={"files": files, **extra})


def changed(report):
    return [(c["action"], c["kind"], c["key"]) for c in report["changes"]]


@pytest.fixture
async def deployed(api):
    files = {**(await pull(api))["files"], "shop.pwa": TABLES + RULES}
    result = await deploy(api, files)
    return api, result["files"]


async def test_plan_changes_nothing(api):
    report = await plan(api, {"shop.pwa": TABLES + RULES})
    assert report["ok"], report["errors"]
    assert {
        ("create", "resource", "orders"),
        ("create", "policy", "staff"),
        ("create", "bucket", "receipts"),
    } <= set(changed(report))
    assert (await api.studio.get(f"{ENV}/policies"))["data"] == []


async def test_deploy_makes_the_environment(deployed):
    api, files = deployed
    assert (await plan(api, files))["changes"] == []
    assert [p["name"] for p in (await api.studio.get(f"{ENV}/policies"))["data"]] == ["staff"]


async def test_files_keep_their_text_and_dashboard_edits_reach_them(deployed):
    api, files = deployed
    assert "# People who work here." in files["shop.pwa"]
    assert (await pull(api))["files"] == files

    await api.studio.put(f"{ENV}/policies/staff", json={"name": "staff", "condition": {"role": "crew"}})

    after = (await pull(api))["files"]["shop.pwa"]
    assert 'condition: role("crew")' in after
    assert "# People who work here." in after
    assert after.split("bucket receipts")[1] == files["shop.pwa"].split("bucket receipts")[1]


async def test_something_made_in_the_dashboard_appears_in_the_code(api):
    await api.studio.post(f"{ENV}/policies", json={"name": "staff", "condition": {"role": "staff"}})
    files = (await pull(api))["files"]
    assert 'condition: role("staff")' in files["access.pwa"]


async def test_a_stale_deploy_is_refused(deployed):
    api, files = deployed
    revision = (await pull(api))["revision"]
    await api.studio.post(f"{ENV}/policies", json={"name": "late", "condition": True})
    with pytest.raises(ServiceError) as caught:
        await deploy(api, files, revision=revision)
    assert caught.value.status == 409
    assert caught.value.body["code"] == "stale"


async def test_deleting_needs_saying_so_and_history_undoes_it(deployed):
    api, files = deployed
    without = {**files, "shop.pwa": files["shop.pwa"].split("# People")[0]}
    report = await plan(api, without)
    assert all(c["destructive"] for c in report["changes"])
    with pytest.raises(ServiceError) as caught:
        await deploy(api, without)
    assert caught.value.body["code"] == "confirm_destructive"
    assert (await api.studio.get(f"{ENV}/policies"))["data"]

    await deploy(api, without, allow_destructive=True)
    assert (await api.studio.get(f"{ENV}/policies"))["data"] == []

    latest = (await api.studio.get(f"{CODE}/history"))["data"][0]
    assert ("delete", "policy", "staff") in [
        (c["action"], c["kind"], c["key"]) for c in latest["changes"]
    ]
    await api.studio.post(
        f"{CODE}/history/{latest['id']}/rollback", json={"allow_destructive": True}
    )
    assert [p["name"] for p in (await api.studio.get(f"{ENV}/policies"))["data"]] == ["staff"]


async def test_dropping_a_column_is_flagged(deployed):
    api, files = deployed
    narrower = {
        **files,
        "shop.pwa": files["shop.pwa"].replace("        total   integer  required\n", ""),
    }
    change = next(c for c in (await plan(api, narrower))["changes"] if c["kind"] == "resource")
    assert change["destructive"] and "removes the column `total`" in change["loses"][0]


async def test_broken_files_change_nothing(api):
    files = {
        "a.pwa": "policy fine {\n    condition: true\n}\n",
        "b.pwa": "policy broken {\n    nope\n}\n",
    }
    report = await plan(api, files)
    assert not report["ok"] and report["errors"][0]["file"] == "b.pwa" and report["changes"] == []
    with pytest.raises(ServiceError) as caught:
        await deploy(api, files)
    assert caught.value.status == 422
    assert (await api.studio.get(f"{ENV}/policies"))["data"] == []


async def test_the_same_thing_twice_is_an_error(api):
    twice = await plan(
        api,
        {
            "a.pwa": "policy p {\n condition: true\n}\n",
            "b.pwa": "policy p {\n condition: false\n}\n",
        },
    )
    assert "already declared in a.pwa" in twice["errors"][0]["message"]


async def test_values_of_secrets_never_appear(api):
    await api.studio.put(
        f"{ENV}/secrets/PAY_KEY", json={"value": "sk_live_do_not_print_1234567890"}
    )
    text = "\n".join((await pull(api))["files"].values())
    assert "secret PAY_KEY" in text
    assert "sk_live" not in text and "ciphertext" not in text


async def test_a_secret_declared_in_code_without_a_value_is_only_a_warning(api):
    report = await plan(api, {"a.pwa": "secret NEW_KEY {}\n"})
    assert report["ok"] and report["changes"] == []
    assert "has no value yet" in report["warnings"][0]["message"]


async def test_completion_over_the_api(deployed):
    api, files = deployed
    text = "policy x {\n    condition: record.\n}\n"
    reply = await api.studio.post(
        f"{CODE}/assist", json={"files": {"x.pwa": text}, "file": "x.pwa", "line": 2, "ch": 22}
    )
    assert "total" in [item["label"] for item in reply["completions"]["items"]]


async def test_file_names_are_checked(api):
    with pytest.raises(ServiceError) as caught:
        await plan(api, {"../../etc/passwd": "policy p {\n condition: true\n}\n"})
    assert caught.value.status == 422


@pytest.mark.parametrize(
    "source",
    [
        'policy p {\n    condition: { neq: ["$record.a", 1] }\n}\n',
        "resource r {\n    fields {\n        x  nosuchtype\n    }\n}\n",
    ],
)
async def test_what_would_only_fail_when_it_runs_is_caught_by_the_plan(api, source):
    report = await plan(api, {"a.pwa": source})
    assert not report["ok"], report
    assert report["errors"][0]["file"] == "a.pwa"


# ── who may ─────────────────────────────────────────────────────────────


def test_code_has_its_own_scope():
    assert scopes.allows(["code:read"], "GET", "/studio/v1/manage/code")
    assert not scopes.allows(["code:read"], "POST", "/studio/v1/manage/code/deploy")
    assert scopes.allows(["code:write"], "POST", "/studio/v1/manage/code/deploy")
    for other in ("resources:*", "functions:*", "secrets:*"):
        assert not scopes.allows([other], "POST", "/studio/v1/manage/code/deploy"), other
    deploy_preset = next(p for p in scopes.PRESETS if p["id"] == "deploy")
    assert not scopes.allows(deploy_preset["scopes"], "POST", "/studio/v1/manage/code/deploy")


async def test_a_very_large_declaration_gets_its_own_file_and_files_stay_moderate(api):
    big = "x" * (project.ALONE + 1)
    await api.studio.post(
        f"{ENV}/mail-templates", json={"name": "huge", "subject": "s", "html": big}
    )
    for i in range(12):
        await api.studio.post(
            f"{ENV}/mail-templates", json={"name": f"m{i}", "subject": "s", "html": "y" * 15_000}
        )
    files = (await pull(api))["files"]
    assert "mail_huge.pwa" in files
    assert all(len(text) <= project.FULL for name, text in files.items() if name != "mail_huge.pwa")
    assert {"mail.pwa", "mail_2.pwa"} <= set(files)
    assert (await plan(api, files))["changes"] == []


async def test_a_large_project_is_laid_out_by_feature(api):
    names = [f"{group}_{i}" for group in ("orders", "pages") for i in range(4)] + ["lonely"]
    for name in names:
        await api.studio.post(
            f"{ENV}/mail-templates", json={"name": name, "subject": "s", "html": "y" * 6_000}
        )
    files = (await pull(api))["files"]
    assert {"mail_orders.pwa", "mail_pages.pwa", "mail.pwa"} <= set(files)
    assert files["mail_orders.pwa"].count("mail_template ") == 4
    assert "lonely" in files["mail.pwa"]
    assert (await plan(api, files))["changes"] == []


async def test_a_small_project_keeps_one_file_for_each_kind(api):
    for i in range(4):
        await api.studio.post(
            f"{ENV}/mail-templates", json={"name": f"orders_{i}", "subject": "s", "html": "hi"}
        )
    assert [name for name in (await pull(api))["files"] if name.startswith("mail")] == ["mail.pwa"]
