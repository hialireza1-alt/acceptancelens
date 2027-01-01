def resolve_priority(value):
    if not isinstance(value, str):
        return None
    folded = value.lower()
    return folded if folded in {"low", "normal", "high"} else None
