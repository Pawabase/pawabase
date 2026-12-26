from pathlib import Path

import pytest

from recovery.swap import NEW, Place


def make(folder: Path, mine=lambda name: name != "logs.db") -> Place:
    (folder / NEW / "sub").mkdir(parents=True)
    for path, text in {"public.db": "now", "logs.db": "logs", f"{NEW}/public.db": "then", f"{NEW}/sub/x": "then"}.items():
        (folder / path).write_text(text)
    return Place(folder, mine)


def seen(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): p.read_text() for p in folder.rglob("*") if p.is_file()}


def test_swap_and_tidy(tmp_path):
    place = make(tmp_path)
    place.swap()
    place.tidy()
    assert seen(tmp_path) == {"public.db": "then", "sub/x": "then", "logs.db": "logs"}


def test_undo(tmp_path):
    place = make(tmp_path)
    place.swap()
    place.undo()
    assert seen(tmp_path) == {"public.db": "now", "logs.db": "logs"}
    place.undo()
    assert seen(tmp_path) == {"public.db": "now", "logs.db": "logs"}


@pytest.mark.parametrize("cut_at", range(12))
@pytest.mark.parametrize("again_at", [None, 0, 1, 2, 3])
def test_cut_short_anywhere_the_project_keeps_its_data(tmp_path, monkeypatch, cut_at, again_at):
    """The server stops at any step of the swap, and perhaps again while that is being undone."""
    place, steps = make(tmp_path), {"left": cut_at}

    def counted(name):
        real = getattr(Path, name)

        def step(self, *args, **more):
            if steps["left"] == 0:
                raise KeyboardInterrupt
            steps["left"] -= 1
            return real(self, *args, **more)

        monkeypatch.setattr(Path, name, step)

    for name in ("rename", "touch", "unlink", "mkdir"):
        counted(name)
    try:
        place.swap()
    except KeyboardInterrupt:
        pass
    if again_at is not None:
        steps["left"] = again_at
        try:
            place.undo()
        except KeyboardInterrupt:
            pass
    steps["left"] = -1
    place.undo()
    assert seen(tmp_path) == {"public.db": "now", "logs.db": "logs"}
