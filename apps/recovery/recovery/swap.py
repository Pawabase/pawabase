"""Putting the rebuilt data in the place of the project's, and back. Only names change, on one disk, so it takes a moment whatever the size.

It can be cut short anywhere (a server that restarts): ``undo`` always ends with the project's own data in its place.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

NEW, OLD, DONE = "restored.new", "before.old", ".all-moved"


class Place:
    """A folder whose entries are replaced: those *mine* says are part of the database."""

    def __init__(self, folder: Path, mine: Callable[[str], bool]) -> None:
        self.folder, self.new, self.old, self._mine = folder, folder / NEW, folder / OLD, mine

    def _entries(self, folder: Path) -> list[Path]:
        return [p for p in folder.iterdir() if p.name not in (NEW, OLD, DONE) and self._mine(p.name)]

    def swap(self) -> None:
        self.old.mkdir(mode=0o700)
        for entry in self._entries(self.folder):
            entry.rename(self.old / entry.name)
        (self.old / DONE).touch()
        for entry in self._entries(self.new):
            entry.rename(self.folder / entry.name)

    def undo(self) -> None:
        if not self.old.exists():
            return self.tidy()
        if (self.old / DONE).exists():  # so what is in the folder is the rebuilt data
            for entry in self._entries(self.folder):
                shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
            (self.old / DONE).unlink()  # from here on, what is in the folder is the project's own again
        for entry in self._entries(self.old):
            entry.rename(self.folder / entry.name)
        self.tidy()

    def tidy(self) -> None:
        for folder in (self.new, self.old):
            if folder.exists():
                shutil.rmtree(folder)
