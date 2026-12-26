"""Packages from npm, fetched for a deploy: the versions are worked out here and written down, so the next deploy gets the same ones.

Nothing a package brings is run while it is installed: its files are unpacked, checked against the registry's checksum, bundled into the
function and thrown away. Only the downloads are kept, up to a limit, so deploying again is quick.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import tarfile
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from functions.deploy.semver import best

NAME = re.compile(r"^(@[a-z0-9~-][a-z0-9._~-]*/)?[a-zA-Z0-9~_-][a-zA-Z0-9._~-]*$")
MAX_PACKAGES = 200
MAX_DOWNLOAD = 20 * 1024 * 1024
MAX_UNPACKED = 120 * 1024 * 1024
MAX_KEPT = 100 * 1024 * 1024
#: Files a bundle never reads: most of what packages weigh.
SKIPPED = (".d.ts", ".d.mts", ".d.cts", ".map", ".md", ".markdown", ".flow", ".node", ".wasm")


class InstallFailed(Exception):
    """In words for the person deploying."""


def package_of(imported: str) -> str:
    """``@scope/name/part`` and ``name/part`` → the package they are from."""
    return "/".join(imported.split("/")[: 2 if imported.startswith("@") else 1])


class Packages:
    def __init__(self, folder: str, registry: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.folder = Path(folder) / "packages"
        self.registry = registry.rstrip("/")
        self.transport = transport

    async def install(self, into: Path, wanted: dict[str, str], lock: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
        """Put *wanted* (``{name: range}``) and all they need in ``into/node_modules``.

        *lock* is what an earlier deploy settled on, ``{"name@range": version}``. Returns the version of each wanted package and the
        new lock.
        """
        self.folder.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(
            timeout=30, transport=self.transport, follow_redirects=True, limits=httpx.Limits(max_connections=8)
        ) as http:
            job = _Install(self, http, into, lock)
            try:
                settled = dict(zip(wanted, await asyncio.gather(*(job.settle(name, spec) for name, spec in wanted.items())), strict=True))
            except BaseException:
                await job.stop()
                raise
            modules = into / "node_modules"
            modules.mkdir(parents=True, exist_ok=True)
            for name, (real, version) in settled.items():
                _link(modules / name, job.place(real, version))
        await asyncio.to_thread(self.trim)
        return {name: version for name, (_, version) in settled.items()}, job.used

    def trim(self) -> None:
        kept = sorted(((f.stat().st_mtime, f.stat().st_size, f) for f in self.folder.glob("*.tgz")), reverse=True)
        total = 0
        for _, size, file in kept:
            total += size
            if total > MAX_KEPT:
                file.unlink(missing_ok=True)


def _link(at: Path, to: Path) -> None:
    at.parent.mkdir(parents=True, exist_ok=True)
    if not at.is_symlink():
        at.symlink_to(to, target_is_directory=True)


class _Install:
    """One install. Each version of a package has a folder of its own, with links beside it to the versions it asked for."""

    def __init__(self, packages: Packages, http: httpx.AsyncClient, into: Path, lock: dict[str, str]) -> None:
        self.packages, self.http, self.into, self.lock = packages, http, into, lock
        self.used: dict[str, str] = {}
        self.about: dict[str, asyncio.Task[dict[str, Any]]] = {}
        self.fetched: dict[tuple[str, str], asyncio.Task[None]] = {}
        self.unpacked = 0

    async def stop(self) -> None:
        """What is still being fetched when another package failed."""
        tasks = [*self.about.values(), *self.fetched.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def place(self, name: str, version: str) -> Path:
        return self.into / "store" / f"{name.replace('/', '+')}@{version}" / "node_modules" / name

    async def _about(self, name: str) -> dict[str, Any]:
        try:
            reply = await self.http.get(
                f"{self.packages.registry}/{quote(name, safe='@')}", headers={"accept": "application/vnd.npm.install-v1+json"}
            )
        except httpx.HTTPError as exc:
            raise InstallFailed("npm could not be reached. Try again in a moment.") from exc
        if reply.status_code == 404:
            raise InstallFailed(f'There is no package called "{name}" on npm.')
        if reply.is_error:
            raise InstallFailed(f"npm answered {reply.status_code} for {name}. Try again in a moment.")
        return reply.json()

    async def settle(self, name: str, spec: str) -> tuple[str, str]:
        """Decide which version of *name* is meant by *spec*, and get it. Returns its real name (an alias has another) and version."""
        asked = f"{name}@{spec}"
        if spec.startswith("npm:"):
            name, _, spec = spec[4:].rpartition("@")
            if not name:
                name, spec = spec, "latest"
        spec = spec.strip() or "*"
        if not NAME.match(name):
            raise InstallFailed(f'"{name}" is not the name of a package.')
        if name not in self.about:
            self.about[name] = asyncio.create_task(self._about(name))
        about = await self.about[name]
        versions = about.get("versions") or {}
        version = self.lock.get(asked)
        if version not in versions:
            version = best(spec, versions, about.get("dist-tags") or {})
        if version not in versions:
            raise InstallFailed(f"There is no version {spec} of {name} on npm.")
        self.used[asked] = version
        if (name, version) not in self.fetched:
            if len(self.fetched) >= MAX_PACKAGES:
                raise InstallFailed(f"It needs more than {MAX_PACKAGES} packages.")
            self.fetched[name, version] = asyncio.create_task(self._fetch(name, version, versions[version]))
            await self.fetched[name, version]
        return name, version

    async def _fetch(self, name: str, version: str, manifest: dict[str, Any]) -> None:
        optional = manifest.get("peerDependenciesMeta") or {}
        peers = {
            peer: spec for peer, spec in (manifest.get("peerDependencies") or {}).items() if not (optional.get(peer) or {}).get("optional")
        }
        needs = {**peers, **(manifest.get("dependencies") or {})}
        for extra in manifest.get("optionalDependencies") or {}:  # mostly native code for one kind of machine
            needs.pop(extra, None)
        _, *settled = await asyncio.gather(
            self._unpack(name, version, manifest), *(self.settle(need, spec) for need, spec in needs.items())
        )
        beside = self.into / "store" / f"{name.replace('/', '+')}@{version}" / "node_modules"
        for need, (real, its) in zip(needs, settled, strict=True):
            if need != name:
                _link(beside / need, self.place(real, its))

    async def _unpack(self, name: str, version: str, manifest: dict[str, Any]) -> None:
        dist = manifest["dist"]
        kept = self.packages.folder / f"{hashlib.sha256(f'{name}@{version}'.encode()).hexdigest()[:32]}.tgz"
        if kept.exists() and await asyncio.to_thread(_matches, kept, dist):
            os.utime(kept)
        else:
            await self._download(name, dist["tarball"], kept)
            if not await asyncio.to_thread(_matches, kept, dist):
                kept.unlink(missing_ok=True)
                raise InstallFailed(f"What npm sent for {name} {version} does not match its checksum, so it was not used.")
        self.unpacked += await asyncio.to_thread(_extract, kept, self.place(name, version), MAX_UNPACKED - self.unpacked)
        if self.unpacked > MAX_UNPACKED:
            raise InstallFailed(f"Its packages are larger than {MAX_UNPACKED >> 20} MB.")

    async def _download(self, name: str, url: str, kept: Path) -> None:
        if urlsplit(url).netloc != urlsplit(self.packages.registry).netloc:
            raise InstallFailed(f"{name} is not kept on npm itself, so it cannot be installed.")
        part = kept.with_suffix(f".{os.urandom(4).hex()}")
        size = 0
        try:
            with part.open("wb") as file:
                async with self.http.stream("GET", url) as reply:
                    if reply.is_error:
                        raise InstallFailed(f"npm answered {reply.status_code} for {name}. Try again in a moment.")
                    async for chunk in reply.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_DOWNLOAD:
                            raise InstallFailed(f"{name} is larger than {MAX_DOWNLOAD >> 20} MB.")
                        file.write(chunk)
            part.replace(kept)
        except httpx.HTTPError as exc:
            raise InstallFailed("npm could not be reached. Try again in a moment.") from exc
        finally:
            part.unlink(missing_ok=True)


def _matches(file: Path, dist: dict[str, Any]) -> bool:
    raw = file.read_bytes()
    strong = [part for part in str(dist.get("integrity") or "").split() if part.startswith("sha512-")]
    if strong:
        return any(base64.b64encode(hashlib.sha512(raw).digest()).decode() == part[7:].split("?")[0] for part in strong)
    return hashlib.sha1(raw).hexdigest() == dist.get("shasum")  # all that the registry has for old packages


def _extract(archive: Path, to: Path, room: int) -> int:
    """Unpack the regular files of *archive*, without its own top folder, and return their size. Stops soon after *room*."""
    size = 0
    root = to.resolve()
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            inside = member.name.lstrip("./").partition("/")[2]
            if not member.isfile() or not inside or inside.endswith(SKIPPED):
                continue
            path = (root / inside).resolve()
            if not path.is_relative_to(root):
                continue
            size += member.size
            if size > room:
                return size
            path.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as source, path.open("wb") as file:  # type: ignore[union-attr]
                while chunk := source.read(1 << 20):
                    file.write(chunk)
    if not (root / "package.json").exists():
        root.mkdir(parents=True, exist_ok=True)
        (root / "package.json").write_text(json.dumps({"name": to.name}))
    return size
