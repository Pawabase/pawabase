"""What webhooks and the headers around them may be called."""

from __future__ import annotations

import re

from functions.store.database import Row

NAME = r"^[a-z0-9][a-z0-9-]{0,62}$"
HEADER = re.compile(r"^[A-Za-z0-9-]{1,100}$")
#: Never shown: the secrets, and what is only for this service.
HIDDEN = {"sealed", "old_sealed", "headers", "failures", "body"}


def view(row: Row) -> Row:
    return {key: value for key, value in row.items() if key not in HIDDEN}
