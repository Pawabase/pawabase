"""Choosing and unpacking npm packages, with a small npm of our own."""

from __future__ import annotations

import base64
import hashlib
import io
import tarfile

import httpx
import pytest

from functions.deploy.packages import InstallFailed, Packages, package_of
from functions.deploy.semver import best


@pytest.mark.parametrize("wanted,found", [
    ("^1.2.0", "1.9.0"), ("~1.2.0", "1.2.9"), ("1.x", "1.9.0"), ("*", "2.1.0"), ("", "2.1.0"), ("latest", "2.1.0"), ("next", "3.0.0-beta.1"), (">=1.2 <1.9", "1.2.9"), ("1.2.0", "1.2.0"),
    ("^0.2.3", "0.2.9"), ("^0.0.3", "0.0.3"), ("1.2.0 - 1.2.9", "1.2.9"), ("^9.0.0", None), ("^9 || ^1.2", "1.9.0"), (">= 2", "2.1.0"), ("^3.0.0-beta.0", "3.0.0-beta.1"), ("<1", "0.2.9"),
    ("=1.2.9", "1.2.9"), ("<=1.2", "1.2.9"), (">1.2", "2.1.0"), ("git+https://x", None),
])  # fmt: skip
def test_ranges_mean_what_npm_says(wanted, found):
    versions = ["0.0.3", "0.0.4", "0.2.3", "0.2.9", "1.2.0", "1.2.9", "1.9.0", "2.1.0", "2.5.0-rc.1", "3.0.0-beta.1"]
    assert best(wanted, versions, {"latest": "2.1.0", "next": "3.0.0-beta.1"}) == found


def test_the_package_an_import_is_from():
    assert [package_of(p) for p in ("zod", "zod/v4", "@a/b", "@a/b/c/d")] == ["zod", "zod", "@a/b", "@a/b"]


class Npm:
    def __init__(self) -> None:
        self.about: dict[str, dict] = {}
        self.files: dict[str, bytes] = {}
        self.asked: list[str] = []

    def add(self, name, version, files=None, **manifest):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz") as tar:
            for path, text in {"package/package.json": "{}", "package/index.js": f"// {name} {version}", **(files or {})}.items():
                info = tarfile.TarInfo(path)
                info.size = len(text)
                tar.addfile(info, io.BytesIO(text.encode()))
        raw, path = out.getvalue(), f"/{name}/-/{version}.tgz"
        self.files[path] = raw
        dist = {"tarball": f"https://npm.test{path}", "integrity": "sha512-" + base64.b64encode(hashlib.sha512(raw).digest()).decode()}
        about = self.about.setdefault(name, {"versions": {}, "dist-tags": {}})
        about["versions"][version] = {"dist": dist, **manifest}
        about["dist-tags"]["latest"] = version

    def __call__(self, request):
        path = request.url.path
        self.asked.append(path)
        if path in self.files:
            return httpx.Response(200, content=self.files[path])
        return httpx.Response(200, json=self.about[path[1:]]) if path[1:] in self.about else httpx.Response(404)


@pytest.fixture
def npm(tmp_path):
    made = Npm()
    made.packages = Packages(str(tmp_path / "data"), "https://npm.test", transport=httpx.MockTransport(made))
    return made


async def test_each_package_gets_the_version_it_asked_for(npm, tmp_path):
    npm.add("b", "1.0.0")
    npm.add("b", "2.0.0", dependencies={"a": "^1.0.0"})  # a circle
    npm.add("a", "1.0.0", dependencies={"b": "^1.0.0"}, optionalDependencies={"native": "1"})
    versions, lock = await npm.packages.install(tmp_path / "one", {"a": "latest", "b": "latest"}, {})
    modules = tmp_path / "one" / "node_modules"
    assert versions == {"a": "1.0.0", "b": "2.0.0"} and "b 2.0.0" in (modules / "b" / "index.js").read_text()
    assert "b 1.0.0" in ((modules / "a").resolve().parent / "b" / "index.js").read_text()
    npm.add("b", "1.5.0")
    _, again = await npm.packages.install(tmp_path / "two", {"a": "1.0.0"}, lock)
    assert again["b@^1.0.0"] == "1.0.0"  # what was written down, not what is new
    npm.asked.clear()
    await npm.packages.install(tmp_path / "three", {"a": "1.0.0"}, lock)
    assert not [path for path in npm.asked if path.endswith(".tgz")]  # kept from before


async def test_what_is_wrong_is_said(npm, tmp_path):
    npm.add("evil", "1.0.0", files={"package/../../../escaped.js": "x"})
    await npm.packages.install(tmp_path / "in" / "one", {"evil": "latest"}, {})
    assert not list(tmp_path.rglob("escaped.js"))
    npm.add("bad", "1.0.0")
    npm.files["/bad/-/1.0.0.tgz"] = npm.files["/evil/-/1.0.0.tgz"]
    npm.add("far", "1.0.0")
    npm.about["far"]["versions"]["1.0.0"]["dist"]["tarball"] = "https://elsewhere.test/far.tgz"
    npm.add("asks", "1.0.0", dependencies={"nothing-like-it": "1"})
    for name, said in (
        ("bad", "checksum"),
        ("far", "not kept on npm"),
        ("asks", 'no package called "nothing-like-it"'),
        ("a b", "not the name"),
    ):
        with pytest.raises(InstallFailed, match=said):
            await npm.packages.install(tmp_path / "x", {name: "latest"}, {})
    with pytest.raises(InstallFailed, match="no version"):
        await npm.packages.install(tmp_path / "x", {"evil": "^7"}, {})
