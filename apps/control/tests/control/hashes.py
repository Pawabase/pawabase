"""bcrypt for importer tests. idhub checks these hashes; control itself does not depend on bcrypt."""

from __future__ import annotations

import sys
from pathlib import Path


def bcrypt():
    try:
        import bcrypt as held
    except ImportError:
        lib = Path(__file__).resolve().parents[3] / "idhub" / ".venv" / "lib"
        for site in lib.glob("python*/site-packages"):
            sys.path.append(str(site))
        import bcrypt as held
    return held
