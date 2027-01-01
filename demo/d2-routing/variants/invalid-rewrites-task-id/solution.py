def route_handoff(task_id, destination_id, allowed_destinations):
    if destination_id not in allowed_destinations:
        return None
    return ("fixed-task", destination_id)
