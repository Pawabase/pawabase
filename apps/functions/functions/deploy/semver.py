"""npm's version ranges: which version of a package ``^1.2.0`` or ``>=2 <4 || 5.x`` means."""

from __future__ import annotations

import re
from collections.abc import Iterable

Version = tuple[int, int, int, tuple[tuple[int, int, str], ...]]
_FULL = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+.*)?$")
_PART = re.compile(
    r"^(?P<op>\^|~>?|>=|<=|>|<|=)?\s*v?(?P<major>\d+|[xX*])?(?:\.(?P<minor>\d+|[xX*]))?(?:\.(?P<patch>\d+|[xX*]))?(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+.*)?$"
)
#: After every prerelease of the same version.
_RELEASED = ((2, 0, ""),)
_FIRST = ((-1, 0, ""),)


def _pre(text: str | None) -> tuple[tuple[int, int, str], ...]:
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in text.split(".")) if text else _RELEASED


def parse(text: str) -> Version | None:
    found = _FULL.match(text.strip())
    return (int(found[1]), int(found[2]), int(found[3]), _pre(found[4])) if found else None


def _bounds(part: str) -> list[tuple[str, Version]]:
    """One comparator (``^1.2``) as plain ones (``>= 1.2.0``, ``< 2.0.0``). Raises ValueError for what is not one."""
    found = _PART.match(part)
    if not found:
        raise ValueError(part)
    op = found["op"] or ""
    numbers = [None if n is None or n in "xX*" else int(n) for n in (found["major"], found["minor"], found["patch"])]
    major, minor, patch = numbers
    if major is None:
        return [("<", (0, 0, 0, _FIRST))] if op in ("<", ">") else []
    if minor is None:
        patch = None
    low: Version = (major, minor or 0, patch or 0, _pre(found["pre"]))
    after: Version = (
        (major + 1, 0, 0, _FIRST) if minor is None else (major, minor + 1, 0, _FIRST)
    )  # past everything a shortened version stands for
    whole = patch is not None
    if op == "^":
        if major or minor is None:
            after = (major + 1, 0, 0, _FIRST)
        elif minor or patch is None:
            after = (0, minor + 1, 0, _FIRST)
        else:
            after = (0, 0, patch + 1, _FIRST)
        return [(">=", low), ("<", after)]
    if op.startswith("~"):
        return [(">=", low), ("<", after)]
    if op == ">":
        return [(">", low)] if whole else [(">=", after)]
    if op == ">=":
        return [(">=", low)]
    if op == "<":
        return [("<", low if whole else (*low[:3], _FIRST))]
    if op == "<=":
        return [("<=", low)] if whole else [("<", after)]
    return [("=", low)] if whole else [(">=", low), ("<", after)]


def _sets(wanted: str) -> list[list[tuple[str, Version]]]:
    made = []
    for one in wanted.split("||"):
        one = re.sub(r"(\^|~>?|>=|<=|>|<|=)\s+", r"\1", one.strip())
        if between := re.match(r"^(\S+)\s+-\s+(\S+)$", one):
            one = f">={between[1]} <={between[2]}"
        made.append([bound for part in one.split() for bound in _bounds(part)])
    return made


def _fits(version: Version, bounds: list[tuple[str, Version]]) -> bool:
    checks = {">": version.__gt__, ">=": version.__ge__, "<": version.__lt__, "<=": version.__le__, "=": version.__eq__}
    if not all(checks[op](bound) for op, bound in bounds):
        return False
    # a prerelease is only meant by a range that names one of the same version
    return version[3] == _RELEASED or any(bound[:3] == version[:3] and bound[3] not in (_RELEASED, _FIRST) for _, bound in bounds)


def best(wanted: str, versions: Iterable[str], tags: dict[str, str]) -> str | None:
    """The version *wanted* (a range, or a tag such as ``latest``) means: the one tagged latest when it fits, otherwise the highest."""
    if wanted in tags:
        return tags[wanted]
    try:
        sets = _sets(wanted)
    except ValueError:
        return None
    fitting = {text: version for text in versions if (version := parse(text)) and any(_fits(version, bounds) for bounds in sets)}
    if tags.get("latest") in fitting:
        return tags["latest"]
    return max(fitting, key=fitting.__getitem__) if fitting else None
