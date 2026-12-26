"""What a plan refuses, or warns about, before a deploy would fail: read from the files alone."""

from control.control.code import app as apps
from control.control.code import project


def problems(src: str) -> tuple[list[str], list[str]]:
    report = project.check({"a.pwa": src})
    return [e["message"] for e in report["errors"]], [w["message"] for w in report["warnings"]]


def test_an_unknown_field_type_is_an_error_at_plan_time():
    errors, _ = problems("resource a {\n    fields {\n        x  nosuchtype\n    }\n}")
    assert errors == ["resource `a`: fields[0]: unknown type 'nosuchtype'"]


def test_a_mail_template_that_does_not_compile_is_an_error():
    errors, _ = problems('mail_template m {\n    html: "<p>{{ name </p>"\n}')
    assert errors and errors[0].startswith("mail_template `m`: html, line 1:")


def test_a_property_the_kind_does_not_have_warns_instead_of_vanishing():
    _, warnings = problems('bucket avatars {\n    descripton: "Profile pictures"\n}')
    assert len(warnings) == 1
    assert warnings[0].startswith("bucket `avatars`: `descripton` isn't one of its properties")


def test_settings_are_checked_as_the_environment_api_checks_them():
    errors, _ = problems('settings {\n    timezone: "Lagos"\n}')
    assert errors == ["settings.timezone: 'Lagos' is not an IANA timezone like Africa/Lagos"]
    assert problems('settings {\n    timezone: "Africa/Lagos"\n    currency: "ngn"\n}') == ([], [])


def test_an_alarm_watches_a_metric_that_exists():
    errors, _ = problems('alarm slow {\n    metric: "latency"\n    threshold: 500\n}')
    assert errors and errors[0].startswith("alarm `slow`: metric is one of requests,")
    assert problems('alarm slow {\n    metric: "latency_p95"\n    threshold: 500\n}') == ([], [])


def test_values_by_environment_match_the_named_one():

    app, _ = apps.read(
        {
            "p.pwa": 'variable SITE {\n    default: "x"\n    values: { production: "p", "acme-shop-staging": "s" }\n}'
        },
    )
    assert apps.resolve(app, None, None, "production") == {"SITE": "p"}
    assert apps.resolve(app, None, None, "acme-shop-staging") == {"SITE": "s"}
    assert apps.resolve(app, None, None, "dev") == {"SITE": "x"}
