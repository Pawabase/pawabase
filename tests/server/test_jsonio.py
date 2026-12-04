"""The JSON codec: what the fast path returns must be what the standard library returns."""

import datetime
import decimal
import json
import math
import uuid

import pytest

from pawabase_server.core import jsonio

pytestmark = pytest.mark.skipif("orjson" not in jsonio.available(), reason="orjson not installed")

SAMPLES = [
    {"a": 1, "b": [1, 2.5, None, True, False], "c": {"d": "é ü 日本 😀"}},
    [],
    {},
    "text",
    {"nested": [{"x": [{"y": 1}]}], "int_key": {1: "a", 2: "b"}},
    {"big": 2**70},
    {"float": 1e16, "neg": -0.0, "small": 1e-7},
    {"slash": "a/b\\c", "quote": 'q"q', "ctrl": "\u0001\n\t"},
]


@pytest.fixture(autouse=True)
def codec():
    jsonio.choose("orjson")
    yield
    jsonio.choose("auto")


@pytest.mark.parametrize("sample", SAMPLES)
def test_dumps_means_the_same_json_as_the_standard_library(sample):
    assert json.loads(jsonio.dumps(sample)) == json.loads(json.dumps(sample))
    assert json.loads(jsonio.dumps(sample, separators=(",", ":"))) == json.loads(json.dumps(sample))


def test_compact_output_is_byte_identical_for_ascii_data():
    data = {"a": [1, 2, {"b": "c"}], "d": None, "e": 1.5}
    assert jsonio.dumps(data, separators=(",", ":")) == json.dumps(data, separators=(",", ":"))


def test_indent_two_matches_and_other_options_fall_back():
    data = {"a": [1, 2], "b": {"c": 3}}
    assert jsonio.dumps(data, indent=2) == json.dumps(data, indent=2)
    assert jsonio.dumps(data, indent=4) == json.dumps(data, indent=4)
    assert jsonio.dumps(data, separators=(";", "=")) == json.dumps(data, separators=(";", "="))
    assert jsonio.dumps({"b": 1, "a": 2}, sort_keys=True) == '{"a":2,"b":1}'


def test_the_default_hook_still_decides_dates_and_other_types():
    stamp = datetime.datetime(2026, 12, 4, 10, 0, tzinfo=datetime.UTC)
    value = {"at": stamp, "id": uuid.UUID(int=5), "n": decimal.Decimal("1.5")}

    def hook(obj):
        return f"<{type(obj).__name__}>"

    assert json.loads(jsonio.dumps(value, default=hook)) == {"at": "<datetime>", "id": str(uuid.UUID(int=5)), "n": "<Decimal>"}
    assert json.loads(json.dumps(value, default=hook))["at"] == "<datetime>"


def test_what_it_cannot_write_raises_as_the_standard_library_does():
    with pytest.raises(TypeError):
        jsonio.dumps({"x": object()})
    loop: list = []
    loop.append(loop)
    with pytest.raises(ValueError):
        jsonio.dumps(loop)
    assert jsonio.dumps({"s": "\ud800"}).startswith("{")  # a lone surrogate: the standard library's escape, not an error


def test_loads_reads_str_and_bytes_and_falls_back_for_the_rest():
    assert jsonio.loads('{"a": [1, 2]}') == {"a": [1, 2]}
    assert jsonio.loads(b'{"a": "\xc3\xa9"}') == {"a": "é"}
    assert jsonio.loads("NaN") != jsonio.loads("NaN") or math.isnan(jsonio.loads("NaN"))
    assert jsonio.loads("[1, 2]", object_hook=lambda d: d) == [1, 2]
    assert jsonio.loads("123456789012345678901234567890") == 123456789012345678901234567890  # orjson would give a float
    assert jsonio.loads('{"id": 12345678901234567890}') == {"id": 12345678901234567890}
    with pytest.raises(json.JSONDecodeError):
        jsonio.loads("{not json")
    with pytest.raises(ValueError):
        jsonio.loads("")


def test_bytes_form_is_compact_utf8():
    assert jsonio.dumps_bytes({"a": "é"}) == '{"a":"é"}'.encode()


def test_install_gives_sillo_the_fast_codec_and_uninstall_gives_it_back():
    import sillo.core.http.response as response

    original = response.json
    try:
        done = jsonio.install("orjson")
        assert done["backend"] == "orjson"
        assert "sillo.core.http.response" in done["patched"]
        assert response.json is jsonio.shim
        assert response.json.JSONDecodeError is json.JSONDecodeError
        again = jsonio.install("orjson")  # twice does not wrap twice
        assert response.json is jsonio.shim and again["backend"] == "orjson"
    finally:
        jsonio.uninstall()
    assert response.json is original


def test_a_json_response_and_a_request_body_go_through_the_same_codec():
    from sillo.core.http.response import JSONResponse

    jsonio.install("orjson")
    try:
        body = JSONResponse({"rows": [{"id": 1, "name": "é"}], "total": 1}).body
        assert json.loads(body) == {"rows": [{"id": 1, "name": "é"}], "total": 1}
        stamp = datetime.datetime(2026, 12, 4, 10, 0)
        fast = json.loads(JSONResponse({"at": stamp, "id": uuid.UUID(int=1)}).body)
        jsonio.uninstall()
        assert fast == json.loads(JSONResponse({"at": stamp, "id": uuid.UUID(int=1)}).body)  # same text as without the codec
    finally:
        jsonio.uninstall()


def test_the_codec_can_be_forced_and_a_missing_one_falls_back():
    assert jsonio.choose("stdlib") == "stdlib"
    assert jsonio.dumps({"a": 1}) == '{"a": 1}'
    assert jsonio.choose("auto") == "orjson"
