import datetime as dt

from recovery.history import Book, History, iso, now, parse


def ago(**what) -> str:
    return iso(now() - dt.timedelta(**what))


def test_only_moments_that_were_kept(tmp_path):
    book = Book(tmp_path)
    book.all = [History("a", "sqlite", ago(days=20), ago(days=5), True), History("b", "sqlite", ago(days=4), ago(minutes=1))]
    assert book.at(now() - dt.timedelta(days=6), "sqlite").id == "a"
    assert book.at(now() - dt.timedelta(days=3), "sqlite").id == "b"
    assert book.at(now() - dt.timedelta(days=4, hours=12), "sqlite") is None  # between the two
    assert book.at(now() - dt.timedelta(days=3), "postgres") is None  # another database's


def test_ranges_stop_at_the_projects_days(tmp_path):
    book = Book(tmp_path)
    book.all = [History("old", "sqlite", ago(days=30), ago(days=9), True), History("a", "sqlite", ago(days=20), ago(days=5), True),
                History("new", "sqlite")]
    (only,) = book.ranges(7, "sqlite")
    assert abs(parse(only["from"]) - (now() - dt.timedelta(days=7))) < dt.timedelta(seconds=5)
    assert [h.id for h in book.outdated(7)] == ["old"]


def test_one_history_is_open_and_it_is_written_down(tmp_path):
    book = Book(tmp_path)
    first, second = book.begin("sqlite"), book.begin("postgres")
    assert first.ended and first.id != second.id
    assert Book(tmp_path).open == second


def test_a_moment_with_another_offset():
    assert iso(parse("2026-12-26T11:00:00+01:00")) == "2026-12-26T10:00:00Z"
