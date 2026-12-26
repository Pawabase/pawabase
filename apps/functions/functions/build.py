"""Turning what someone wrote (TypeScript or JavaScript) into the one script the runner takes, or saying which line is wrong."""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from functions.settings import Settings

MAX_SOURCE = 256 * 1024
MAX_CODE = 2 * 1024 * 1024
SECONDS = 20


#: esbuild's own words: ``✘ [ERROR] Unexpected "}"`` and, a line or two below, ``    function.ts:3:7:``.
ERROR = re.compile(r"\[ERROR\] (?P<message>.+?)\n(?:\s*\n)?(?:\s+(?P<file>\S+?):(?P<line>\d+):(?P<column>\d+):)?")


class BuildFailed(Exception):
    """``problems``: ``[{message, line, column}]``."""

    def __init__(self, problems: list[dict[str, Any]]) -> None:
        super().__init__(problems[0]["message"] if problems else "The function could not be built.")
        self.problems = problems


async def build(source: str, settings: Settings) -> str:
    if len(source.encode()) > MAX_SOURCE:
        raise BuildFailed([{"message": "The code is longer than 256 KB.", "line": None, "column": None}])
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "out.js"
        process = await asyncio.create_subprocess_exec(
            settings.esbuild, "--bundle", "--format=cjs", "--platform=neutral", "--main-fields=module,main", "--conditions=import,browser", "--target=es2022",
            "--loader=ts", "--sourcefile=function.ts", "--log-level=error", "--log-limit=20", f"--outfile={out}", "--color=false",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            env={"NODE_PATH": settings.packages, "PATH": os.environ.get("PATH", "")}, cwd=folder,
        )  # fmt: skip
        try:
            _, said = await asyncio.wait_for(process.communicate(source.encode()), SECONDS)
        except TimeoutError as exc:
            process.kill()
            raise BuildFailed([{"message": "Building it took too long.", "line": None, "column": None}]) from exc
        if process.returncode:
            raise BuildFailed(problems(said.decode("utf-8", "replace")))
        code = out.read_text()
    if len(code.encode()) > MAX_CODE:
        raise BuildFailed([{"message": "With its packages the function is larger than 2 MB.", "line": None, "column": None}])
    return code


def problems(said: str) -> list[dict[str, Any]]:
    found = []
    for match in ERROR.finditer(said):
        message, mine = match["message"], match["file"] == "function.ts"
        if missing := re.match(r'Could not resolve "([^"]+)"', message):
            message = f'"{missing[1]}" is not a package functions can import. @pawabase/client is.'
        found.append({"message": message, "line": int(match["line"]) if mine else None, "column": int(match["column"]) + 1 if mine else None})
    return found or [{"message": "The function could not be built.", "line": None, "column": None}]
