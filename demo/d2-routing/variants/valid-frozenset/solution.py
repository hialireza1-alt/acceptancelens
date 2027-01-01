def route_handoff(task_id, destination_id, allowed_destinations):
    allowed = frozenset(allowed_destinations)
    return (task_id, destination_id) if destination_id in allowed else None
