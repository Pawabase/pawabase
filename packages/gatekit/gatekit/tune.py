"""How this process looks for memory to free, set once it has started."""

from __future__ import annotations

import gc


def settle() -> None:
    """Leave everything loaded so far (modules, routes, models: it lives as long as the process) out of every later search, and search less often.

    Python looks through new objects after every 700 of them, which one list of rows passes several times.
    """
    gc.collect()
    gc.freeze()
    gc.set_threshold(5_000, 20, 20)
