"""What realtime notes down for Analytics: what is connected now, and what was sent since the last note."""

from realtime import container


def test_standing_numbers_are_sent_as_they_are_and_counters_as_what_was_added(monkeypatch):
    sent = []
    monkeypatch.setattr(container, "measure", lambda name, value: sent.append((name, value)))
    container.report({"connections": 3, "delivered": 10}, {})
    container.report({"connections": 2, "delivered": 14}, {"connections": 3, "delivered": 10})
    container.report({"connections": 0, "delivered": 1}, {"connections": 2, "delivered": 14})  # restarted
    assert [v for n, v in sent if n == "realtime_connections"] == [3, 2, 0]
    assert [v for n, v in sent if n == "realtime_delivered"] == [10, 4, 0]
