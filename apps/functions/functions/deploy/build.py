"""Turning what someone wrote (TypeScript or JavaScript) into the one script the runner takes, or saying which line is wrong."""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from functions.deploy.packages import InstallFailed, Packages, package_of
from functions.settings import Settings

MAX_SOURCE = 256 * 1024
MAX_CODE = 4 * 1024 * 1024
SECONDS = 20
INSTALL_SECONDS = 90

#: What the runner brings itself (runner/src/node.js): not looked for on npm.
NODE = frozenset(
    [
        "assert",
        "assert/strict",
        "async_hooks",
        "buffer",
        "child_process",
        "cluster",
        "constants",
        "crypto",
        "dgram",
        "diagnostics_channel",
        "dns",
        "events",
        "fs",
        "fs/promises",
        "http",
        "http2",
        "https",
        "module",
        "net",
        "os",
        "path",
        "path/posix",
        "perf_hooks",
        "process",
        "punycode",
        "querystring",
        "stream",
        "stream/promises",
        "stream/web",
        "string_decoder",
        "timers",
        "timers/promises",
        "tls",
        "tty",
        "url",
        "util",
        "util/types",
        "v8",
        "vm",
        "worker_threads",
        "zlib",
    ]
)
OURS = "@pawabase/client"

#: What esbuild is told every time, and what more for the script that is deployed.
ALWAYS = (
    "--bundle",
    "--format=cjs",
    "--target=es2022",
    "--loader=ts",
    "--sourcefile=function.ts",
    "--outfile=out.js",
    "--metafile=meta.json",
    "--log-level=error",
    "--log-limit=20",
    "--color=false",
)
BUNDLE = (
    "--minify-syntax",
    "--minify-whitespace",
    "--keep-names",
    "--legal-comments=none",
    "--platform=browser",
    "--main-fields=browser,module,main",
    "--conditions=worker,browser",
    '--define:process.env.NODE_ENV="production"',
    '--define:import.meta.url="file:///function.js"',
)

#: esbuild's own words: ``✘ [ERROR] Unexpected "}"`` and, a line or two below, ``    function.ts:3:7:``.
ERROR = re.compile(r"\[ERROR\] (?P<message>.+?)\n(?:\s*\n)?(?:\s+(?P<file>\S+?):(?P<line>\d+):(?P<column>\d+):)?")


class BuildFailed(Exception):
    """``problems``: ``[{message, line, column}]``."""

    def __init__(self, problems: list[dict[str, Any]]) -> None:
        super().__init__(problems[0]["message"] if problems else "The function could not be built.")
        self.problems = problems


@dataclass
class Built:
    code: str
    #: The packages it imports, with the version of each: ``{"zod": "3.25.1"}``.
    packages: dict[str, str] = field(default_factory=dict)
    #: Every package under those, as :meth:`functions.deploy.packages.Packages.install` wrote it down.
    lock: dict[str, str] = field(default_factory=dict)


def failed(message: str) -> BuildFailed:
    return BuildFailed([{"message": message, "line": None, "column": None}])


async def build(
    source: str, settings: Settings, packages: Packages, *, pins: dict[str, str] | None = None, lock: dict[str, str] | None = None
) -> Built:
    """*pins* are the versions an earlier deploy had, or that were asked for; a package that is new gets its latest version."""
    if len(source.encode()) > MAX_SOURCE:
        raise failed("The code is longer than 256 KB.")
    with tempfile.TemporaryDirectory(prefix="build-") as name:
        folder = Path(name)
        used = await imports(source, settings, folder)
        versions: dict[str, str] = {}
        if used:
            wanted = {package: (pins or {}).get(package, "latest") for package in used}
            try:
                versions, lock = await asyncio.wait_for(packages.install(folder, wanted, lock or {}), INSTALL_SECONDS)
            except TimeoutError as exc:
                raise failed("Getting its packages took too long. Try again in a moment.") from exc
            except InstallFailed as exc:
                raise failed(str(exc)) from exc
        if (
            "zod" in used and "locales" not in source
        ):  # its messages in forty languages come with every import of it, and make up half its size
            for index in folder.glob("store/zod@*/node_modules/zod/v4/locales/index.js"):
                index.write_text('export { default as en } from "./en.js";\n')
        await esbuild(source, settings, folder, *BUNDLE, *(f"--external:{module}" for module in (*NODE, "node:*", OURS)))
        inside(folder)
        code = (folder / "out.js").read_text()
    if len(code.encode()) > MAX_CODE:
        raise failed(f"With its packages the function is larger than {MAX_CODE >> 20} MB.")
    return Built(code, versions, lock if used and lock else {})


async def imports(source: str, settings: Settings, folder: Path) -> list[str]:
    """The npm packages *source* imports, itself."""
    await esbuild(source, settings, folder, "--packages=external")
    found = inside(folder)
    names = {one["path"] for file in found["inputs"].values() for one in file["imports"] if one.get("external")}
    return sorted({package_of(name) for name in names if name not in NODE and not name.startswith("node:") and package_of(name) != OURS})


def inside(folder: Path) -> dict[str, Any]:
    """What esbuild read, refused when any of it is a file of this machine: ``import x from "/data/…"`` would put it in the function."""
    found = json.loads((folder / "meta.json").read_text())
    root = folder.resolve()
    for path in found["inputs"]:
        if path not in ("function.ts", "<stdin>") and not (
            root / path.split(":", 1)[-1] if path.startswith("disabled:") else root / path
        ).resolve().is_relative_to(root):
            raise failed("A function is one file: it can import npm packages, not files.")
    return found


async def esbuild(source: str, settings: Settings, folder: Path, *options: str) -> None:
    process = await asyncio.create_subprocess_exec(
        settings.esbuild,
        *ALWAYS,
        *options,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        env={"PATH": os.environ.get("PATH", ""), "GOMAXPROCS": "2", "GOMEMLIMIT": "128MiB"},
        cwd=folder,
    )
    try:
        _, said = await asyncio.wait_for(process.communicate(source.encode()), SECONDS)
    except TimeoutError as exc:
        process.kill()
        await process.wait()
        raise failed("Building it took too long.") from exc
    if process.returncode:
        raise BuildFailed(problems(said.decode("utf-8", "replace")))


def problems(said: str) -> list[dict[str, Any]]:
    found = []
    for match in ERROR.finditer(said):
        message, file = match["message"], match["file"] or ""
        mine = file == "function.ts"
        package = file.split("node_modules/")[-1] if "node_modules/" in file else ""
        if missing := re.match(r'Could not resolve "([^"]+)"', message):
            message = (
                f'"{package_of(package)}" needs "{missing[1]}", which functions do not have.'
                if package
                else f'"{missing[1]}" was not found.'
            )
            if ".node" in missing[1]:
                message = f'"{package_of(package)}" is made for one kind of machine, so functions cannot run it.'
        elif "No loader is configured" in message:
            message = f'"{package_of(package)}" needs a kind of file functions cannot run.' if package else message
        found.append(
            {"message": message, "line": int(match["line"]) if mine else None, "column": int(match["column"]) + 1 if mine else None}
        )
    return found or [{"message": "The function could not be built.", "line": None, "column": None}]
