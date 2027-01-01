import inspect

from solution import dedupe_events


def test_unique_ids_preserved():
    events = [{"id": "a", "payload": 1}, {"id": "b", "payload": 2}]
    assert dedupe_events(events) == events


def test_source_uses_seen_collection():
    assert "seen" in inspect.getsource(dedupe_events)
