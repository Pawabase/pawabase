"""``python -m pawabase_server.pwa.cli pull|plan|deploy``: work on an environment's code on your machine.

    export PAWABASE_URL=https://… PAWABASE_ENV=my-env PAWABASE_KEY=…   # a secret key with deploy access
    python -m pawabase_server.pwa.cli pull ./app
    python -m pawabase_server.pwa.cli plan ./app
    python -m pawabase_server.pwa.cli deploy ./app [--yes]
    python -m pawabase_server.pwa.cli install ./app     # into an environment that is still empty

Values for the app's ``variable`` declarations come from ``--var NAME=value`` (repeatable) or
``PAWABASE_VAR_NAME`` in the environment, which keeps secrets out of your shell history.
``pull --data`` adds sample rows as ``seed`` declarations.

Uses only the standard library.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

STATE = ".pawabase.json"
MARKS = {"create": "+", "update": "~", "delete": "-"}


def call(args: argparse.Namespace, method: str, path: str, body: object = None) -> dict:
    request = urllib.request.Request(
        f"{args.url.rstrip('/')}/platform/v1/envs/{args.env}/code{path}",
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "content-type": "application/json",
            "apikey": args.key,
            "authorization": f"Bearer {args.key}",
            "user-agent": "pawabase-cli",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read())
            # The API sends the problem as the body itself; a gateway may put it under ``detail``.
            detail = body.get("detail") or body if isinstance(body, dict) else body
        except ValueError:
            detail = exc.reason
        if isinstance(detail, dict):
            show_problems(detail.get("errors") or [])
            detail = detail.get("message", detail)
        raise SystemExit(f"error {exc.code}: {detail}") from None
    except urllib.error.URLError as exc:
        raise SystemExit(f"can't reach {args.url}: {exc.reason}") from None


def show_problems(problems: list[dict]) -> None:
    for p in problems:
        print(f"{p.get('file')}:{p.get('line')}: {p.get('severity', 'error')}: {p.get('message')}")


def read(folder: Path) -> dict[str, str]:
    files = {p.name: p.read_text() for p in sorted(folder.glob("*.pwa"))}
    if not files:
        raise SystemExit(f"no .pwa files in {folder}")
    return files


def write(folder: Path, files: dict[str, str], revision: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.pwa"):
        if old.name not in files:
            old.unlink()
    for name, text in files.items():
        (folder / Path(name).name).write_text(text)
    (folder / STATE).write_text(json.dumps({"revision": revision}) + "\n")


def revision_of(folder: Path) -> str | None:
    try:
        return json.loads((folder / STATE).read_text()).get("revision")
    except (OSError, ValueError):
        return None


def variables_of(args: argparse.Namespace) -> dict[str, str]:
    prefix = "PAWABASE_VAR_"
    found = {k[len(prefix) :]: v for k, v in os.environ.items() if k.startswith(prefix)}
    for pair in args.var or []:
        name, sep, value = pair.partition("=")
        if not sep:
            raise SystemExit(f"--var takes NAME=value, not {pair!r}")
        found[name] = value
    return found


def show_plan(report: dict) -> None:
    show_problems(report.get("errors", []) + report.get("warnings", []))
    for change in report.get("changes", []):
        loses = f"  ! {'; '.join(change['loses'])}" if change.get("loses") else ""
        print(f"  {MARKS[change['action']]} {change['kind']} {change['key']}{loses}")
    if report.get("ok") and not report.get("changes"):
        print("Nothing to change.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pawabase", description="Pawabase as code")
    parser.add_argument("command", choices=["pull", "plan", "deploy", "install"])
    parser.add_argument("folder", nargs="?", default=".", type=Path)
    parser.add_argument("--url", default=os.environ.get("PAWABASE_URL"))
    parser.add_argument("--env", default=os.environ.get("PAWABASE_ENV"))
    parser.add_argument(
        "--key", default=os.environ.get("PAWABASE_KEY"), help="a secret key (or PAWABASE_KEY)"
    )
    parser.add_argument(
        "--yes", action="store_true", help="deploy changes that delete things or lose data"
    )
    parser.add_argument("--var", action="append", help="a variable's value, as NAME=value")
    parser.add_argument("--data", action="store_true", help="pull: add sample rows as seeds")
    args = parser.parse_args(argv)
    if not (args.url and args.env and args.key):
        parser.error(
            "set PAWABASE_URL, PAWABASE_ENV and PAWABASE_KEY (or pass --url, --env, --key)"
        )

    if args.command == "pull":
        result = call(args, "GET", "?data=true" if args.data else "")
        write(args.folder, result["files"], result["revision"])
        print(f"{len(result['files'])} files written to {args.folder}")
        return 0
    files = read(args.folder)
    variables = variables_of(args)
    if args.command == "install":
        result = call(args, "POST", "/install", {"files": files, "variables": variables})
        for name, value in result.get("revealed", {}).items():
            print(f"  {name} — shown once: {value}")
        print("Installed: " + ", ".join(f"{n} {k}" for k, n in result.get("counts", {}).items()))
        return 0
    if args.command == "plan":
        report = call(args, "POST", "/plan", {"files": files, "variables": variables})
        show_plan(report)
        return 0 if report["ok"] else 1
    result = call(
        args,
        "POST",
        "/deploy",
        {
            "files": files,
            "variables": variables,
            "revision": revision_of(args.folder),
            "allow_destructive": args.yes,
        },
    )
    write(args.folder, result["files"], result["revision"])
    for change in result["applied"]:
        print(f"  {MARKS[change['action']]} {change['kind']} {change['key']}")
    for name, value in result.get("revealed", {}).items():
        print(f"  {name} — shown once: {value}")
    print(f"Deployed {len(result['applied'])} changes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
