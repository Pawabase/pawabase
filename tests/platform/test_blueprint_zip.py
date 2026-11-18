"""Blueprints as a zip of YAML files: plan, install a whole app into new environments, export it back out."""

import base64
import io
import zipfile

import pytest

from pawabase_server.blueprints import BlueprintError, Bundle, BundleError, load, plan, prepare
from pawabase_server.core.clients import ServiceError

P = "/platform/v1"

BLUEPRINT = """\
blueprint: 2
name: Store
description: A small shop
environments: [shop]
variables:
  GOOGLE_SECRET: {description: Google OAuth client secret, secret: true}
  STRIPE_KEY: {description: Stripe secret key, secret: true}
  SUPPORT_EMAIL: {description: Where support mail goes, secret: false, default: help@example.com}
include:
  - auth.yml
  - tables/*.yml
  - flows/*.yml
settings:
  public_docs: true
secrets:
  STRIPE_KEY: ${STRIPE_KEY}
roles:
  editor: {description: Edits the catalogue, permissions: [products.write]}
org_permissions:
  invoices.read: Read the organization's invoices
org_roles:
  billing: {name: Billing, permissions: [invoices.read]}
policies:
  editors: {condition: {role: editor}}
mail_templates:
  - name: welcome
    subject: Welcome to the store
    html: !file mail/welcome.html
ai:
  providers:
    acme: {kind: openai, key: "${STRIPE_KEY}"}
  models:
    chat: {provider: acme, upstream: gpt-test, policy: authenticated}
realtime_channels:
  "orders:*": {kind: public, subscribe: authenticated, publish: service}
data:
  products: !csv data/products.csv
"""

AUTH = """\
auth:
  email_code_enabled: true
  passkeys_enabled: true
  password_min_length: 12
  emails:
    support: ${SUPPORT_EMAIL}
  providers:
    google:
      enabled: true
      client_id: google-client-id
      client_secret: ${GOOGLE_SECRET}
"""

PRODUCTS = """\
tables:
  products:
    fields:
      - {name: title, type: string, required: true}
      - {name: price, type: number}
    operations:
      list: {enabled: true, policy: public}
      create: {enabled: true, policy: editors}
"""

FLOW = """\
flows:
  - name: echo
    definition:
      nodes:
        - {id: in, data: {block: trigger.http, config: {}}}
        - {id: out, data: {block: response.return, config: {body: "{{ input.body }}"}}}
      edges: [{source: in, target: out}]
"""

FILES = {
    "blueprint.yml": BLUEPRINT,
    "auth.yml": AUTH,
    "tables/products.yml": PRODUCTS,
    "flows/echo.yml": FLOW,
    "mail/welcome.html": "<h1>Welcome</h1><p>Glad you're here.</p>",
    "data/products.csv": "title,price\nLamp,25.5\nChair,80\n",
}
VARIABLES = {"GOOGLE_SECRET": "g-secret", "STRIPE_KEY": "sk_test_1"}


def zipped(files, folder=""):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for path, text in files.items():
            archive.writestr(folder + path, text)
    return out.getvalue()


def payload(files=FILES, variables=VARIABLES, environments=None):
    body = {"bundle": base64.b64encode(zipped(files)).decode(), "variables": variables}
    if environments:
        body["environments"] = environments
    return body


# ── reading a bundle ─────────────────────────────────────────────────────


def test_includes_files_and_csv_are_read_into_one_document():
    loaded = load(Bundle.from_files(FILES))
    doc = loaded.document
    assert doc["tables"]["products"]["fields"][0]["name"] == "title"
    assert doc["flows"][0]["name"] == "echo"
    assert doc["mail_templates"][0]["html"].startswith("<h1>Welcome")
    assert doc["data"]["products"] == [
        {"title": "Lamp", "price": 25.5},
        {"title": "Chair", "price": 80},
    ]
    assert loaded.variables == {"GOOGLE_SECRET", "STRIPE_KEY", "SUPPORT_EMAIL"}
    assert "tables/products.yml" in loaded.files and "mail/welcome.html" in loaded.files


def test_a_bundle_zipped_inside_its_folder_reads_the_same():
    bundle = Bundle.from_zip(zipped(FILES, folder="store/"))
    assert "blueprint.yml" in bundle.files and "tables/products.yml" in bundle.files


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({"blueprint.yml": "blueprint: 2", "../evil.yml": "x: 1"}, "may not leave"),
        ({"blueprint.yml": "blueprint: 2", "run.sh": "rm -rf /"}, "only"),
        ({"other.yml": "x: 1"}, "needs a blueprint.yml"),
        ({"blueprint.yml": "blueprint: 2\ninclude: [nope.yml]"}, "no file 'nope.yml'"),
        (
            {"blueprint.yml": "blueprint: 2\ninclude: [parts/*.yml]"},
            "nothing in the bundle matches",
        ),
        (
            {
                "blueprint.yml": "blueprint: 2\ninclude: [a.yml]",
                "a.yml": "include: [blueprint.yml]",
            },
            "included again",
        ),
        ({"blueprint.yml": "blueprint: 2\nx: !file ../../etc/passwd"}, "outside the bundle"),
        ({"blueprint.yml": "blueprint: [2"}, "not valid YAML"),
    ],
)
def test_unsafe_or_broken_bundles_are_refused(files, message):
    with pytest.raises(BundleError, match=message):
        load(Bundle.from_zip(zipped(files)))


def test_plan_lists_variables_and_what_would_be_built_without_creating_anything():
    result = plan(load(Bundle.from_files(FILES)), {"GOOGLE_SECRET": "x"})
    assert result["ok"] and result["problem"] is None
    assert result["missing"] == ["STRIPE_KEY"]
    support = next(v for v in result["variables"] if v["name"] == "SUPPORT_EMAIL")
    assert support["required"] is False and support["default"] == "help@example.com"
    assert (
        result["counts"]["tables"] == 1
        and result["counts"]["flows"] == 1
        and result["counts"]["data_rows"] == 2
    )
    assert result["environments"] == ["shop"]
    assert result["inline_credentials"] == []


def test_plan_points_out_credentials_written_into_the_file():
    files = {**FILES, "auth.yml": AUTH.replace("${GOOGLE_SECRET}", "GOCSPX-4f9a7c2e81b3d6f0a5e9")}
    assert plan(load(Bundle.from_files(files)), VARIABLES)["inline_credentials"] == [
        "auth.providers.google.client_secret"
    ]


def test_a_missing_variable_or_a_bad_section_stops_it_before_anything_is_built():
    with pytest.raises(BlueprintError, match="supply STRIPE_KEY"):
        prepare(load(Bundle.from_files(FILES)), {"GOOGLE_SECRET": "x"})
    bad = {**FILES, "blueprint.yml": BLUEPRINT + "\nwidgets: {}\n"}
    with pytest.raises(BlueprintError, match="not a blueprint section"):
        prepare(load(Bundle.from_files(bad)), VARIABLES)
    wrong = {
        **FILES,
        "tables/products.yml": PRODUCTS.replace(
            "    operations:", "    id_type: banana\n    operations:"
        ),
    }
    with pytest.raises(BlueprintError) as caught:
        prepare(load(Bundle.from_files(wrong)), VARIABLES)
    assert caught.value.where.startswith("tables[products]")


# ── installing a whole app ───────────────────────────────────────────────


async def test_installing_builds_the_whole_app_with_its_settings_sign_in_and_data(api):
    answer = await api.studio.post(f"{P}/blueprints/install", json=payload())
    assert answer["environments"] == ["shop"]
    report = answer["blueprint"]
    assert report["installed"]["tables"] == 1 and report["installed"]["data_rows"] == 2

    env = await api.studio.get(f"{P}/envs/shop")
    auth = env.get("auth") or {}
    assert auth.get("email_code_enabled") is True and auth.get("password_min_length") == 12
    assert (auth.get("emails") or {}).get("support") == "help@example.com"  # a declared default
    assert (env.get("settings") or {}).get("public_docs") is True

    secrets = await api.studio.get(f"{P}/envs/shop/secrets")
    assert "STRIPE_KEY" in [
        s["name"] for s in (secrets.get("data", secrets) if isinstance(secrets, dict) else secrets)
    ]

    tables = await api.studio.get(f"{P}/envs/shop/resources")
    assert "products" in [t["name"] for t in tables.get("data", tables)]
    flows = await api.studio.get(f"{P}/envs/shop/flows")
    assert "echo" in [f["name"] for f in flows.get("data", flows)]
    template = await api.studio.get(f"{P}/envs/shop/mail-templates/welcome")
    assert "Glad you're here" in template["html"]
    models = await api.studio.get(f"{P}/envs/shop/ai/models")
    assert "chat" in [m["alias"] for m in models.get("data", models)]
    channels = await api.studio.get(f"{P}/envs/shop/realtime-channels")
    assert "orders:*" in [c["pattern"] for c in channels.get("data", channels)]

    rows = await api.studio.get(f"{P}/envs/shop/database/tables/products/rows")
    assert sorted(r["title"] for r in rows["data"]) == ["Chair", "Lamp"]


async def test_a_blueprint_that_fails_halfway_leaves_no_environment_behind(api):
    files = {
        **FILES,
        "tables/products.yml": PRODUCTS.replace("policy: editors", "policy: nobody_like_this"),
    }
    with pytest.raises(ServiceError) as caught:
        await api.studio.post(f"{P}/blueprints/install", json=payload(files))
    assert caught.value.status == 422
    assert caught.value.body["where"].startswith("tables[products]")
    with pytest.raises(ServiceError) as gone:
        await api.studio.get(f"{P}/envs/shop")
    assert gone.value.status == 404
    # nothing it made survives under the name (the AI provider, roles, secrets): the fixed blueprint installs cleanly
    answer = await api.studio.post(f"{P}/blueprints/install", json=payload())
    assert answer["environments"] == ["shop"]


async def test_install_refuses_without_its_credentials_and_creates_nothing(api):
    with pytest.raises(ServiceError) as caught:
        await api.studio.post(f"{P}/blueprints/install", json=payload(variables={}))
    assert caught.value.status == 422 and "supply" in caught.value.body["problem"]


async def test_the_plan_route_reads_a_multipart_upload(api):
    response = await api.http.post(
        f"{P}/blueprints/plan",
        files={"file": ("store.zip", zipped(FILES), "application/zip")},
        data={"variables": '{"GOOGLE_SECRET": "x"}'},
        headers=api.studio.headers(),
    )
    assert response.status_code == 200, response.text
    assert response.json()["missing"] == ["STRIPE_KEY"]


# ── exporting and installing again ───────────────────────────────────────


async def test_an_exported_bundle_installs_into_a_new_environment_as_the_same_app(api):
    await api.studio.post(f"{P}/blueprints/install", json=payload())
    response = await api.http.get(
        f"{P}/envs/shop/blueprint.zip", params={"data": "true"}, headers=api.studio.headers()
    )
    assert response.status_code == 200 and response.headers["content-type"].startswith(
        "application/zip"
    )
    bundle = Bundle.from_zip(response.content)
    assert (
        "blueprint.yml" in bundle.files
        and "flows/echo.yml" in bundle.files
        and "mail/welcome.yml" in bundle.files
    )
    text = b"\n".join(bundle.files.values()).decode()
    assert "g-secret" not in text and "sk_test_1" not in text  # credentials never leave

    result = plan(load(bundle))
    assert {"STRIPE_KEY", "AUTH_PROVIDERS_GOOGLE_CLIENT_SECRET"} <= set(result["missing"])
    body = {
        "bundle": base64.b64encode(response.content).decode(),
        "variables": {name: "x" for name in result["missing"]},
        "environments": ["shop-copy"],
    }
    await api.studio.post(f"{P}/blueprints/install", json=body)
    tables = await api.studio.get(f"{P}/envs/shop-copy/resources")
    assert "products" in [t["name"] for t in tables.get("data", tables)]
    flows = await api.studio.get(f"{P}/envs/shop-copy/flows")
    assert "echo" in [f["name"] for f in flows.get("data", flows)]
    rows = await api.studio.get(f"{P}/envs/shop-copy/database/tables/products/rows")
    assert len(rows["data"]) == 2


async def test_the_json_blueprint_routes_say_they_are_deprecated(api):
    response = await api.http.get(f"{P}/envs/development/blueprint", headers=api.studio.headers())
    assert response.status_code == 200
    assert response.headers.get("deprecation") and "blueprints/install" in response.headers.get(
        "link", ""
    )


# ── installing into an environment that already exists ───────────────────


async def test_installing_into_an_empty_environment_builds_the_app_there(api):
    await api.studio.post(f"{P}/envs", json={"name": "fresh"})
    answer = await api.studio.post(f"{P}/envs/fresh/blueprint/install", json=payload())
    assert answer["environment"] == "fresh"
    assert answer["blueprint"]["installed"]["tables"] == 1
    tables = await api.studio.get(f"{P}/envs/fresh/resources")
    assert "products" in [t["name"] for t in tables.get("data", tables)]
    rows = await api.studio.get(f"{P}/envs/fresh/database/tables/products/rows")
    assert len(rows["data"]) == 2
    # the rehearsal environment is gone
    envs = await api.studio.get(f"{P}/envs")
    assert not [e for e in envs["data"] if e["name"].startswith("bp-")]
    # a second app is refused: the environment is no longer empty
    with pytest.raises(ServiceError) as again:
        await api.studio.post(f"{P}/envs/fresh/blueprint/install", json=payload())
    assert again.value.status == 409


async def test_a_blueprint_that_fails_leaves_the_existing_environment_as_it_was(api):
    await api.studio.post(f"{P}/envs", json={"name": "fresh"})
    files = {
        **FILES,
        "tables/products.yml": PRODUCTS.replace("policy: editors", "policy: nobody_like_this"),
    }
    with pytest.raises(ServiceError) as caught:
        await api.studio.post(f"{P}/envs/fresh/blueprint/install", json=payload(files))
    assert caught.value.status == 422
    assert caught.value.body["where"].startswith("tables[products]")
    tables = await api.studio.get(f"{P}/envs/fresh/resources")
    assert tables.get("data", tables) == []
    secrets = await api.studio.get(f"{P}/envs/fresh/secrets")
    assert not (secrets.get("data", secrets) if isinstance(secrets, dict) else secrets)
    envs = await api.studio.get(f"{P}/envs")
    assert [e["name"] for e in envs["data"]] == ["fresh"] or "fresh" in [
        e["name"] for e in envs["data"]
    ]
    assert not [e for e in envs["data"] if e["name"].startswith("bp-")]
    # and the fixed blueprint then installs
    answer = await api.studio.post(f"{P}/envs/fresh/blueprint/install", json=payload())
    assert answer["environment"] == "fresh"


async def test_a_hosted_project_cannot_set_infrastructure_through_a_blueprint(api):
    from pawabase_server.core.context import STUDIO_PROJECT_HEADER

    await api.studio.post(f"{P}/envs", json={"name": "fresh"})
    files = {**FILES, "blueprint.yml": BLUEPRINT + "infra:\n  storage: {driver: local}\n"}
    with pytest.raises(ServiceError) as caught:
        await api.studio.request(
            "POST",
            f"{P}/envs/fresh/blueprint/install",
            json=payload(files),
            headers={STUDIO_PROJECT_HEADER: "anything"},
        )
    assert caught.value.status == 403
