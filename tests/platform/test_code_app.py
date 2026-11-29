"""``project``, ``variable`` and ``seed``: what makes a set of .pwa files an app."""

from __future__ import annotations

from tests.platform.test_code import CODE, ENV, pull

APP = """
project "Shop" {
    description: "A small shop"
    version: "1.0.0"
    environments: ["development", "production"]
}

variable SITE_URL { default: "https://example.com", values: { production: "https://shop.example" } }
variable PAY_KEY { secret: true }

secret PAY_KEY { value: "${PAY_KEY}" }

resource products {
    fields {
        name  string  required
        price  integer
    }
}

mail_template welcome {
    subject: "Visit ${SITE_URL}"
    html: "<a href='${SITE_URL}'>Hello {{ name }}</a>"
}

seed products {
    rows: [{ name: "Tee", price: 5000 }, { name: "Cap", price: 2500 }]
}
"""


async def run(api, files, **body):
    return await api.studio.post(f"{CODE}/plan", json={"files": files, **body})


async def test_an_app_deploys_with_its_variables_and_seed(api):
    files = {"app.pwa": APP}
    report = await run(api, files, variables={"PAY_KEY": "sk_live_value"})
    assert report["ok"], report["errors"]
    assert report["project"]["name"] == "Shop"
    assert {"action": "create", "kind": "seed", "key": "products", "rows": 2}.items() <= report[
        "changes"
    ][-1].items()
    assert "sk_live_value" not in str(report)

    body = await api.studio.post(
        f"{CODE}/deploy",
        json={
            "files": files,
            "variables": {"PAY_KEY": "sk_live_value", "SITE_URL": "https://mine.test"},
        },
    )
    assert "sk_live_value" not in str(body)
    # The files keep the variables as written.
    assert "${SITE_URL}" in body["files"]["app.pwa"]
    template = await api.studio.get(f"{ENV}/mail-templates/welcome")
    assert template["subject"] == "Visit https://mine.test"
    rows = await api.studio.get(f"{ENV}/resources/products/records")
    assert len(rows["data"]) == 2

    # The non-secret value is remembered; nothing changes and the seed is not run again.
    again = await run(api, (await pull(api))["files"])
    assert again["ok"] and again["changes"] == [], again
    assert "${SITE_URL}" in (await pull(api))["files"]["app.pwa"]


async def test_a_variable_with_no_value_stops_the_deploy(api):
    report = await run(
        api, {"a.pwa": 'variable SITE\nmail_template t { subject: "${SITE}", html: "x" }'}
    )
    assert not report["ok"]
    assert "SITE" in report["errors"][0]["message"]


async def test_a_secrets_value_is_never_written_in_code(api):
    report = await run(api, {"a.pwa": 'secret K { value: "sk_live_written_down" }'})
    assert not report["ok"]
    report = await run(
        api,
        {"a.pwa": 'variable K { secret: true }\nmail_template t { subject: "${K}", html: "x" }'},
        variables={"K": "v"},
    )
    assert not report["ok"] and "secret variable" in report["errors"][0]["message"]


async def test_data_can_be_taken_with_the_code(api):
    await api.studio.post(
        f"{CODE}/deploy", json={"files": {"app.pwa": APP}, "variables": {"PAY_KEY": "k"}}
    )
    files = (await api.studio.get(f"{CODE}?data=true"))["files"]
    assert "seed products" in "".join(files.values())


async def test_organisation_roles_and_permissions_read_back(api):
    files = {
        "a.pwa": """
org_permission "invoices.read" { description: "Read invoices" }
org_role accountant { name: "Accountant", permissions: ["invoices.read"] }
"""
    }
    await api.studio.post(f"{CODE}/deploy", json={"files": files})
    pulled = (await pull(api))["files"]
    assert "org_role accountant" in "".join(pulled.values())
    assert (await run(api, pulled))["changes"] == []


async def test_a_hooks_signing_secret_comes_from_a_variable(api):
    files = {
        "a.pwa": """
variable HOOK_KEY { secret: true }
flow pay {\n    on request\n    done = return 200 {}\n}
inbound_hook pay { secret: "${HOOK_KEY}", target_type: "flow", target: "pay" }
"""
    }
    report = await run(api, files, variables={"HOOK_KEY": "whsec_mine_0123456789"})
    assert report["ok"], report["errors"]
    body = await api.studio.post(
        f"{CODE}/deploy", json={"files": files, "variables": {"HOOK_KEY": "whsec_mine_0123456789"}}
    )
    assert "whsec_mine" not in str(body)
    assert body["revealed"] == {}
    refused = await run(
        api,
        {
            "a.pwa": 'inbound_hook x { secret: "written-down", target: "pay" }\nflow pay {\n    on request\n    done = return 200 {}\n}'
        },
    )
    assert not refused["ok"]
