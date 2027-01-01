from solution import resolve_priority


def test_all_allowed_values_are_preserved():
    for value in ("low", "normal", "high"):
        assert resolve_priority(value) == value


def test_unknown_value_is_rejected():
    assert resolve_priority("urgent") is None


def test_wrong_case_is_rejected():
    assert resolve_priority("HIGH") is None
