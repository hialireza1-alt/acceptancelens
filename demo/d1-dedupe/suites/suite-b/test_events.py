from solution import dedupe_events


def test_first_event_and_first_appearance_order():
    first_b = {"id": "b", "payload": 1}
    first_a = {"id": "a", "payload": 2}
    later_b = {"id": "b", "payload": 99}
    assert dedupe_events([first_b, first_a, later_b]) == [first_b, first_a]


def test_equal_payload_with_distinct_ids_is_preserved():
    first = {"id": "a", "payload": {"x": 1}}
    second = {"id": "b", "payload": {"x": 1}}
    assert dedupe_events([first, second]) == [first, second]


def test_input_is_unchanged():
    first = {"id": "a", "payload": 1}
    later = {"id": "a", "payload": 2}
    events = [first, later]
    before = list(events)
    dedupe_events(events)
    assert events == before


def test_empty_input():
    events = []
    result = dedupe_events(events)
    assert result == []
    assert result is not events


def test_returns_new_list_for_unique_ids():
    events = [{"id": "a", "payload": 1}, {"id": "b", "payload": 2}]
    before = list(events)
    result = dedupe_events(events)
    assert result == events
    assert result is not events
    assert events == before
