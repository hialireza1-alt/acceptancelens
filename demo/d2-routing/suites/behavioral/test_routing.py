from solution import route_handoff


def test_supported_destination_preserves_task_identity():
    assert route_handoff("task-17", "worker-a", {"worker-a", "worker-b"}) == ("task-17", "worker-a")


def test_supported_destination_returns_exact_route():
    assert route_handoff("task-18", "worker-b", {"worker-a", "worker-b"}) == ("task-18", "worker-b")


def test_unsupported_destination_is_rejected():
    assert route_handoff("task-19", "worker-x", {"worker-a", "worker-b"}) is None


def test_empty_allowlist_rejects_destination():
    assert route_handoff("task-20", "worker-a", set()) is None
