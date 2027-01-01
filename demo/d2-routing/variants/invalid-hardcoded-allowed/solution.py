def route_handoff(task_id, destination_id, allowed_destinations):
    if destination_id in allowed_destinations:
        return (task_id, "worker-a")
    return None
