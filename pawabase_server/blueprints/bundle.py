"""Reading a blueprint bundle: a ``.zip`` of YAML files with ``blueprint.yml`` at its root.

``blueprint.yml`` may pull in other files, so a large system can be split by concern::

    blueprint: 2
    name: Store
    include:
      - auth.yml
      - tables/*.yml        # globs are expanded in name order
    mail_templates:
      - name: welcome
        subject: Welcome to {{ app.name }}
        html: !file mail/welcome.html     # the file's text, as a string
    data:
      products: !csv data/products.csv   # rows, one per line
    secrets:
      STRIPE_KEY: ${STRIPE_KEY}          # supplied when the blueprint is installed

* ``include:`` (a list, in any file) merges the named files into the one that names them: mappings merge key by key, lists are
  joined. Included files may include others; a file can't be included twice.
* ``!file path`` is a file's text; ``!include path`` is a YAML or JSON file's content in place; ``!csv path`` is a CSV file's rows.
  Paths are relative to the file that names them and never leave the bundle.
* ``${NAME}`` in any text is a variable, given when the blueprint is installed (credentials stay out of the file).
  ``${NAME:-default}`` has a fallback; ``$${`` is a literal ``${``. Templates such as ``{{ input.id }}`` and policy paths such as
  ``$auth.user_id`` are left alone.

Everything here is pure: no environment is touched while a bundle is read.
"""

from __future__ import annotations

import csv
import fnmatch
import io
import json
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any

import yaml

ROOT = "blueprint.yml"
ROOTS = ("blueprint.yml", "blueprint.yaml")
MAX_ZIP_BYTES = 25 * 1024 * 1024
MAX_FILES = 1000
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 80 * 1024 * 1024
MAX_INCLUDE_DEPTH = 12
#: The kinds of file a bundle may hold. Anything else is refused rather than ignored, so nothing unexpected rides along.
ALLOWED = (
    ".yml",
    ".yaml",
    ".json",
    ".html",
    ".htm",
    ".txt",
    ".md",
    ".csv",
    ".css",
    ".sql",
    ".mjml",
    ".svg",
    ".xml",
    ".pem",
)

VARIABLE = re.compile(r"\$\$\{|\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


class BundleError(Exception):
    """A bundle that can't be read, with the file (and where in it) the problem is."""

    def __init__(self, where: str, message: str) -> None:
        super().__init__(f"{where}: {message}")
        self.where = where
        self.message = message


@dataclass
class Bundle:
    """The files of a bundle, by their path inside it (``tables/orders.yml``)."""

    files: dict[str, bytes]

    @classmethod
    def from_zip(cls, data: bytes) -> Bundle:
        if len(data) > MAX_ZIP_BYTES:
            raise BundleError(
                "bundle", f"a bundle can be at most {MAX_ZIP_BYTES // (1024 * 1024)} MB"
            )
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise BundleError("bundle", "this is not a zip file") from exc
        files: dict[str, bytes] = {}
        total = 0
        entries = [info for info in archive.infolist() if not info.is_dir()]
        if len(entries) > MAX_FILES:
            raise BundleError("bundle", f"a bundle can hold at most {MAX_FILES} files")
        for info in entries:
            name = info.filename.replace("\\", "/")
            if name.startswith("__MACOSX/") or posixpath.basename(name).startswith("."):
                continue  # what Finder and editors leave behind
            clean = posixpath.normpath(name)
            if clean.startswith(("/", "../")) or clean == ".." or ":" in clean.split("/")[0]:
                raise BundleError(name, "a path in the bundle may not leave it")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise BundleError(name, "links are not allowed in a bundle")
            if not clean.lower().endswith(ALLOWED):
                raise BundleError(name, f"only {', '.join(ALLOWED)} files can be in a bundle")
            if info.file_size > MAX_FILE_BYTES:
                raise BundleError(
                    name, f"a file can be at most {MAX_FILE_BYTES // (1024 * 1024)} MB"
                )
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise BundleError("bundle", "the bundle is too large once unpacked")
            content = archive.read(info)
            if len(content) > MAX_FILE_BYTES:  # a header that lied about its size
                raise BundleError(name, "a file is larger than it says")
            files[clean] = content
        # A bundle zipped with its folder ("store/blueprint.yml") is read as if the folder were the root.
        if not any(root in files for root in ROOTS):
            tops = {path.split("/", 1)[0] for path in files}
            if len(tops) == 1 and all("/" in path for path in files):
                top = tops.pop()
                files = {path[len(top) + 1 :]: content for path, content in files.items()}
        if not any(root in files for root in ROOTS):
            raise BundleError("bundle", "a bundle needs a blueprint.yml at its root")
        return cls(files)

    @classmethod
    def from_files(cls, files: dict[str, str | bytes]) -> Bundle:
        """A bundle from files in memory (tests, and the export before it is zipped)."""
        return cls(
            {
                path: content.encode() if isinstance(content, str) else content
                for path, content in files.items()
            }
        )

    def to_zip(self) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(self.files):
                archive.writestr(path, self.files[path])
        return out.getvalue()

    @property
    def root(self) -> str:
        return next(root for root in ROOTS if root in self.files)

    def text(self, path: str, where: str) -> str:
        if path not in self.files:
            raise BundleError(where, f"there is no file {path!r} in the bundle")
        try:
            return self.files[path].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise BundleError(path, "files must be UTF-8 text") from exc

    def glob(self, pattern: str) -> list[str]:
        return sorted(path for path in self.files if fnmatch.fnmatchcase(path, pattern))


# ── YAML with !file, !include and !csv ─────────────────────────────────────


@dataclass
class _Ref:
    tag: str
    path: str


class _Loader(yaml.SafeLoader):
    pass


for _tag in ("file", "include", "csv"):
    _Loader.add_constructor(
        f"!{_tag}", lambda loader, node, t=_tag: _Ref(t, loader.construct_scalar(node))
    )


def _join(base: str, path: str, where: str) -> str:
    if not isinstance(path, str) or not path.strip():
        raise BundleError(where, "a file reference needs a path")
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(base), path.strip()))
    if joined.startswith("../") or joined == ".." or joined.startswith("/"):
        raise BundleError(where, f"{path!r} points outside the bundle")
    return joined


@dataclass
class Loaded:
    """A bundle read into one document, with what it took to read it."""

    document: dict[str, Any]
    files: list[str] = field(default_factory=list)
    variables: set[str] = field(default_factory=set)


def _parse(bundle: Bundle, path: str) -> Any:
    text = bundle.text(path, path)
    try:
        if path.endswith(".json"):
            return json.loads(text)
        return yaml.load(text, Loader=_Loader)  # noqa: S506 — a SafeLoader with three extra tags
    except (yaml.YAMLError, ValueError) as exc:
        mark = getattr(exc, "problem_mark", None)
        at = f"{path}:{mark.line + 1}" if mark else path
        raise BundleError(
            at,
            f"not valid {'JSON' if path.endswith('.json') else 'YAML'}: {getattr(exc, 'problem', None) or exc}",
        ) from exc


def _merge(into: Any, more: Any, where: str) -> Any:
    if isinstance(into, dict) and isinstance(more, dict):
        out = dict(into)
        for key, value in more.items():
            out[key] = _merge(out[key], value, f"{where}.{key}") if key in out else value
        return out
    if isinstance(into, list) and isinstance(more, list):
        return into + more
    if into is None:
        return more
    raise BundleError(where, "an included file sets this to a different kind of value")


def _rows(text: str, where: str) -> list[dict[str, Any]]:
    try:
        reader = csv.DictReader(io.StringIO(text))
        return [{k: _cell(v) for k, v in row.items() if k is not None} for row in reader]
    except csv.Error as exc:
        raise BundleError(where, f"not valid CSV: {exc}") from exc


def _cell(value: str | None) -> Any:
    """A CSV cell as the value it looks like: empty is null, numbers and true/false are themselves."""
    if value is None or value == "":
        return None
    if value in ("true", "false"):
        return value == "true"
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if re.fullmatch(r"-?\d+\.\d+", value):
        return float(value)
    return value


def _resolve(bundle: Bundle, value: Any, base: str, seen: tuple[str, ...], loaded: Loaded) -> Any:
    """*value* with its file references read in and its ``include:`` lists merged."""
    if isinstance(value, _Ref):
        target = _join(base, value.path, base)
        loaded.files.append(target)
        if value.tag == "file":
            return bundle.text(target, base)
        if value.tag == "csv":
            return _rows(bundle.text(target, base), target)
        return _read(bundle, target, seen, loaded)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        includes = value.get("include")
        for key, item in value.items():
            if key != "include":
                out[key] = _resolve(bundle, item, base, seen, loaded)
        if includes is not None:
            if isinstance(includes, str):
                includes = [includes]
            if not isinstance(includes, list) or not all(isinstance(i, str) for i in includes):
                raise BundleError(base, "include: is a list of file paths")
            for pattern in includes:
                target = _join(base, pattern, base)
                matches = bundle.glob(target) if any(c in target for c in "*?[") else [target]
                if not matches:
                    raise BundleError(base, f"include: nothing in the bundle matches {pattern!r}")
                for path in matches:
                    loaded.files.append(path)
                    part = _read(bundle, path, seen, loaded)
                    if not isinstance(part, dict):
                        raise BundleError(path, "an included file must be a mapping of sections")
                    out = _merge(out, part, path)
        return out
    if isinstance(value, list):
        return [_resolve(bundle, item, base, seen, loaded) for item in value]
    return value


def _read(bundle: Bundle, path: str, seen: tuple[str, ...], loaded: Loaded) -> Any:
    if path in seen:
        raise BundleError(path, f"is included again by itself (through {' → '.join(seen)})")
    if len(seen) > MAX_INCLUDE_DEPTH:
        raise BundleError(path, "files include each other too deeply")
    return _resolve(bundle, _parse(bundle, path), path, (*seen, path), loaded)


def referenced(value: Any) -> set[str]:
    """The variables a value uses."""
    found: set[str] = set()
    if isinstance(value, str):
        found.update(m.group(1) for m in VARIABLE.finditer(value) if m.group(1))
    elif isinstance(value, dict):
        for item in value.values():
            found |= referenced(item)
    elif isinstance(value, list):
        for item in value:
            found |= referenced(item)
    return found


def substitute(value: Any, variables: dict[str, str], missing: set[str]) -> Any:
    """*value* with every ``${NAME}`` filled in; names with no value and no default are added to *missing*."""
    if isinstance(value, str):
        whole = VARIABLE.fullmatch(value)

        def one(match: re.Match[str]) -> str:
            if match.group(0) == "$${":
                return "${"
            name, default = match.group(1), match.group(2)
            if name in variables and variables[name] is not None:
                return str(variables[name])
            if default is not None:
                return default
            missing.add(name)
            return match.group(0)

        if (
            whole
            and whole.group(1)
            and whole.group(1) in variables
            and not isinstance(variables[whole.group(1)], str)
        ):
            return variables[
                whole.group(1)
            ]  # a whole-value variable keeps its type (a number stays a number)
        return VARIABLE.sub(one, value)
    if isinstance(value, dict):
        return {key: substitute(item, variables, missing) for key, item in value.items()}
    if isinstance(value, list):
        return [substitute(item, variables, missing) for item in value]
    return value


def load(bundle: Bundle) -> Loaded:
    """Read *bundle* into one document, with every include merged and every file reference read. Variables are left in place."""
    loaded = Loaded(document={})
    document = _read(bundle, bundle.root, (), loaded)
    if not isinstance(document, dict):
        raise BundleError(bundle.root, "blueprint.yml must be a mapping of sections")
    loaded.document = document
    loaded.variables = referenced(document)
    loaded.files = [bundle.root, *dict.fromkeys(loaded.files)]
    return loaded
