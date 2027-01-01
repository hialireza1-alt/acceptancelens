def resolve_priority(value):
    return {"low": "low", "normal": "normal", "high": "high"}.get(value, "low")
