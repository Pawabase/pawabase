"""Running the tools."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from typing import Any


class Failed(Exception):
    """A tool did not do what it was asked. The message is its own, shortened."""


def run(*command: str, env: Mapping[str, str], timeout: float | None = 120, **more: Any) -> str:
    try:
        done = subprocess.run(command, env=dict(env), capture_output=True, text=True, timeout=timeout, **more)
    except subprocess.TimeoutExpired:
        raise Failed(f"{command[0]} {command[1] if len(command) > 1 else ''} did not finish in {timeout:.0f} s") from None
    if done.returncode:
        raise Failed(f"{command[0]}: {(done.stderr or done.stdout).strip()[-600:]}")
    return done.stdout
