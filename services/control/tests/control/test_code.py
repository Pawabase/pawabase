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

FLOWS = """
route POST "/orders/{id}/pay" {
    handler: "pay"
    policy: "public"
}

# Take a pending order and mark it paid.
flow pay {
    on request
    order = orders.get(input.params.id) else fail 404 "No such order"
    if order.status == "pending" and order.total > 0 {
        paid = orders.update(order.id, { status: "paid" })
        emit "order.paid" { order_id: order.id }
        return 200 paid
    } else {
        fail 409 "Already paid"
    }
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
    files = {**(await pull(api))["files"], "shop.pwa": TABLES + FLOWS}
    result = await deploy(api, files)
    return api, result["files"]


async def test_plan_changes_nothing(api):
    report = await plan(api, {"shop.pwa": TABLES + FLOWS})
    assert report["ok"], report["errors"]
    assert {
        ("create", "resource", "orders"),
        ("create", "flow", "pay"),
        ("create", "route", "POST /orders/{id}/pay"),
    } <= set(changed(report))
    assert (await api.studio.get(f"{ENV}/flows"))["data"] == []


async def test_deploy_makes_the_environment_and_the_flow_runs(deployed):
    api, files = deployed
    assert (await plan(api, files))["changes"] == []
    headers = api.context_headers("development")
    order = await api.http.post("/rest/v1/orders/missing/pay", json={}, headers=headers)
    assert order.status_code == 404
    assert "No such order" in order.text


async def test_files_keep_their_text_and_dashboard_edits_reach_them(deployed):
    api, files = deployed
    assert "# Take a pending order and mark it paid." in files["shop.pwa"]
    assert (await pull(api))["files"] == files

    row = next(r for r in (await api.studio.get(f"{ENV}/routes"))["data"] if r["handler"] == "pay")
    body = {k: row[k] for k in ("method", "path", "handler")}
    await api.studio.put(f"{ENV}/routes/{row['id']}", json={**body, "policy": "authenticated"})

    after = (await pull(api))["files"]["shop.pwa"]
    assert 'policy: "authenticated"' in after
    assert "# Take a pending order and mark it paid." in after
    assert after.split("flow pay")[1] == files["shop.pwa"].split("flow pay")[1]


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
    without = {**files, "shop.pwa": files["shop.pwa"].split("route POST")[0]}
    report = await plan(api, without)
    assert all(c["destructive"] for c in report["changes"])
    with pytest.raises(ServiceError) as caught:
        await deploy(api, without)
    assert caught.value.body["code"] == "confirm_destructive"
    assert (await api.studio.get(f"{ENV}/flows"))["data"]

    await deploy(api, without, allow_destructive=True)
    assert (await api.studio.get(f"{ENV}/flows"))["data"] == []

    latest = (await api.studio.get(f"{CODE}/history"))["data"][0]
    assert ("delete", "flow", "pay") in [
        (c["action"], c["kind"], c["key"]) for c in latest["changes"]
    ]
    await api.studio.post(
        f"{CODE}/history/{latest['id']}/rollback", json={"allow_destructive": True}
    )
    assert [f["name"] for f in (await api.studio.get(f"{ENV}/flows"))["data"]] == ["pay"]


async def test_dropping_a_column_is_flagged(deployed):
    api, files = deployed
    narrower = {
        **files,
        "shop.pwa": files["shop.pwa"].replace("        total   integer  required\n", ""),
    }
    narrower["shop.pwa"] = narrower["shop.pwa"].replace(" and order.total > 0", "")
    change = next(c for c in (await plan(api, narrower))["changes"] if c["kind"] == "resource")
    assert change["destructive"] and "removes the column `total`" in change["loses"][0]


async def test_broken_files_change_nothing(api):
    files = {
        "a.pwa": "policy fine {\n    condition: true\n}\n",
        "b.pwa": "flow broken {\n    nope\n}\n",
    }
    report = await plan(api, files)
    assert not report["ok"] and report["errors"][0]["file"] == "b.pwa" and report["changes"] == []
    with pytest.raises(ServiceError) as caught:
        await deploy(api, files)
    assert caught.value.status == 422
    assert (await api.studio.get(f"{ENV}/policies"))["data"] == []


async def test_the_same_thing_twice_and_a_route_to_nowhere_are_errors(api):
    twice = await plan(
        api,
        {
            "a.pwa": "policy p {\n condition: true\n}\n",
            "b.pwa": "policy p {\n condition: false\n}\n",
        },
    )
    assert "already declared in a.pwa" in twice["errors"][0]["message"]
    nowhere = await plan(api, {"a.pwa": 'route GET "/x" {\n    handler: "ghost"\n}\n'})
    assert "isn't declared" in nowhere["errors"][0]["message"]


async def test_values_of_secrets_never_appear(api):
    await api.studio.put(
        f"{ENV}/secrets/PAY_KEY", json={"value": "sk_live_do_not_print_1234567890"}
    )
    await api.studio.post(
        f"{ENV}/webhooks", json={"name": "out", "url": "https://example.com/hook"}
    )
    text = "\n".join((await pull(api))["files"].values())
    assert "secret PAY_KEY" in text
    assert "sk_live" not in text and "whsec" not in text and "ciphertext" not in text


async def test_a_secret_declared_in_code_without_a_value_is_only_a_warning(api):
    report = await plan(api, {"a.pwa": "secret NEW_KEY {}\n"})
    assert report["ok"] and report["changes"] == []
    assert "has no value yet" in report["warnings"][0]["message"]


async def test_completion_over_the_api(deployed):
    api, files = deployed
    text = "flow x {\n    on request\n    orders.\n}\n"
    reply = await api.studio.post(
        f"{CODE}/assist", json={"files": {"x.pwa": text}, "file": "x.pwa", "line": 3, "ch": 11}
    )
    assert "list" in [item["label"] for item in reply["completions"]["items"]]


async def test_file_names_are_checked(api):
    with pytest.raises(ServiceError) as caught:
        await plan(api, {"../../etc/passwd": "policy p {\n condition: true\n}\n"})
    assert caught.value.status == 422


@pytest.mark.parametrize(
    "source",
    [
        'policy p {\n    condition: { neq: ["$record.a", 1] }\n}\n',
        'flow f {\n    on request\n    x = control.if(condition: { neq: ["$input.a", 1] })\n}\n',
        "flow empty {\n}\n",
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
    for other in ("resources:*", "flowdefs:*", "webhooks:*", "secrets:*"):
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
