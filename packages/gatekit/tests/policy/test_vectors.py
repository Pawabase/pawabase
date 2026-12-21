"""Runs the language-neutral cases in vectors/: any implementation of the policy engine must pass the same files."""

import json
from pathlib import Path

import pytest

from gatekit.policy import Context, PolicyError, compile_filter, evaluate, normalize

VECTORS = Path(__file__).resolve().parent / "vectors"
EVALUATE = json.loads((VECTORS / "evaluate.json").read_text())
COMPILE = json.loads((VECTORS / "compile.json").read_text())


@pytest.mark.parametrize("case", EVALUATE, ids=[c["name"] for c in EVALUATE])
def test_evaluate(case):
    ctx = Context(**case["context"])
    assert evaluate(case["condition"], ctx, case.get("policies")).allowed is case["allowed"]


@pytest.mark.parametrize("case", COMPILE, ids=[c["name"] for c in COMPILE])
def test_compile(case):
    assert compile_filter(case["condition"], case["auth"], case.get("policies")).as_dict() == case["filter"]


def test_placeholders_can_start_later():
    assert compile_filter("owner", {"sub": "u1"}, first_param=4).sql == '"owner_id" = $4'


@pytest.mark.parametrize("bad", [{"role": 3}, {"compare": {"left": "record.a", "op": "like"}}, {"a": 1, "b": 2}, 5, {"aal": "aal9"}])
def test_malformed_conditions_are_refused(bad):
    with pytest.raises(PolicyError):
        normalize(bad)
    assert evaluate(bad, Context()).allowed is False
    assert compile_filter(bad, {"sub": "u"}).kind == "none"
