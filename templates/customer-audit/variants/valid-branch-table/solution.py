def resolve_priority(value):
    if value == "low":
        return "low"
    if value == "normal":
        return "normal"
    if value == "high":
        return "high"
    return None
