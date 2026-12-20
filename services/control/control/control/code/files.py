"""What may be sent as a set of ``.pwa`` files."""

from __future__ import annotations

from sillo.exceptions import HTTPException

MAX_SOURCE = 20_000_000


def code_files(files: dict[str, str]) -> dict[str, str]:
    if sum(len(text) for text in files.values()) > MAX_SOURCE:
        raise HTTPException(status_code=413, detail="the code is too large")
    out = {}
    for name, text in files.items():
        stem = name.removesuffix(".pwa")
        if not stem or not stem.replace("_", "").replace("-", "").isalnum() or len(stem) > 64:
            raise HTTPException(
                status_code=422, detail=f"{name!r} isn't a file name: letters, digits, - and _ only"
            )
        out[f"{stem}.pwa"] = text
    return out
