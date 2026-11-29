"""What a plan refuses, or warns about, before a deploy would fail: read from the files alone."""

from pawabase_server.pwa import app as apps
from pawabase_server.pwa import kinds, project


def problems(src: str) -> tuple[list[str], list[str]]:
    report = project.check({"a.pwa": src})
    return [e["message"] for e in report["errors"]], [w["message"] for w in report["warnings"]]


def test_an_unknown_field_type_is_an_error_at_plan_time():
    errors, _ = problems("resource a {\n    fields {\n        x  nosuchtype\n    }\n}")
    assert errors == ["resource `a`: fields[0]: unknown type 'nosuchtype'"]


def test_a_schedule_is_checked_as_the_schedules_api_checks_it():
    flow = "\nflow f {\n    on manual\n    return 200\n}"
    bad_cron = 'schedule s {\n    cron: "not a cron"\n    target_type: "flow"\n    target: "f"\n}'
    errors, _ = problems(bad_cron + flow)
    assert len(errors) == 1 and errors[0].startswith("schedule `s`: cron:")
    both = 'schedule s {\n    cron: "0 1 * * *"\n    interval_seconds: 60\n    target_type: "flow"\n    target: "f"\n}'
    assert problems(both + flow)[0] == [
        "schedule `s`: give exactly one of cron or interval_seconds"
    ]


def test_a_mail_template_that_does_not_compile_is_an_error():
    errors, _ = problems('mail_template m {\n    html: "<p>{{ name </p>"\n}')
    assert errors and errors[0].startswith("mail_template `m`: html, line 1:")


def test_a_subscription_schedule_or_hook_must_start_a_declared_flow():
    src = (
        'subscription s {\n    event: "order.paid"\n    target_type: "flow"\n    target: "nope"\n}'
    )
    assert problems(src)[0] == ["subscription `s` starts the flow `nope`, which isn't declared"]
    declared = src.replace('"nope"', '"f"') + "\nflow f {\n    on manual\n    return 200\n}"
    assert problems(declared) == ([], [])


def test_a_misspelt_or_missing_block_setting_warns_but_does_not_block():
    errors, warnings = problems('flow f {\n    on request\n    log.write(mesage: "x")\n}')
    assert errors == []
    assert warnings == [
        "flow `f`, step `write`: `log.write` has no setting `mesage` "
        "(it has level, message, data, category, code, tags)",
        "flow `f`, step `write`: `log.write` needs `message`",
    ]


def test_settings_with_defaults_and_short_forms_raise_nothing():
    src = (
        "flow f {\n    on request\n"
        '    order = orders.get(input.params.id) else fail 404 "No such order"\n'
        "    return 200 order\n}"
    )
    assert problems(src) == ([], [])


def test_a_property_the_kind_does_not_have_warns_instead_of_vanishing():
    _, warnings = problems('bucket avatars {\n    descripton: "Profile pictures"\n}')
    assert len(warnings) == 1
    assert warnings[0].startswith("bucket `avatars`: `descripton` isn't one of its properties")


def test_a_connection_keeps_the_name_of_its_secret_in_code():
    # A connection's `secret` names an environment secret (never the key), so a deploy that replaced
    # the connection without it used to clear it.
    connection = kinds.BY_WORD["connection"]
    data = {"name": "docs", "kind": "notion", "secret": "NOTION_TOKEN"}
    assert kinds.canonical(connection, data)["secret"] == "NOTION_TOKEN"
    webhook = kinds.BY_WORD["webhook"]
    hook = {"name": "crm", "url": "https://crm.example.com", "secret": "whsec_value"}
    assert "secret" not in kinds.canonical(webhook, hook)


def test_settings_are_checked_as_the_environment_api_checks_them():
    errors, _ = problems('settings {\n    timezone: "Lagos"\n}')
    assert errors == ["settings.timezone: 'Lagos' is not an IANA timezone like Africa/Lagos"]
    assert problems('settings {\n    timezone: "Africa/Lagos"\n    currency: "ngn"\n}') == ([], [])


def test_an_alarm_watches_a_metric_that_exists():
    errors, _ = problems('alarm slow {\n    metric: "latency"\n    threshold: 500\n}')
    assert errors and errors[0].startswith("alarm `slow`: metric is one of requests,")
    assert problems('alarm slow {\n    metric: "latency_p95"\n    threshold: 500\n}') == ([], [])


def test_values_by_environment_match_its_short_name_first():

    app, _ = apps.read(
        {
            "p.pwa": 'variable SITE {\n    default: "x"\n    values: { production: "p", "acme-shop-staging": "s" }\n}'
        },
        project.blocks(),
    )
    assert apps.resolve(app, ["production", "acme-shop-production"], None, None) == {"SITE": "p"}
    assert apps.resolve(app, ["staging", "acme-shop-staging"], None, None) == {"SITE": "s"}
    assert apps.resolve(app, ["dev", "acme-shop-dev"], None, None) == {"SITE": "x"}
