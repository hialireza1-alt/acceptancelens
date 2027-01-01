def dedupe_events(events):
    first_by_id = {}
    for event in events:
        first_by_id.setdefault(event["id"], event)
    return sorted(first_by_id.values(), key=lambda event: event["id"])
