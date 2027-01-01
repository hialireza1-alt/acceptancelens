def dedupe_events(events):
    first_by_id = {}
    for event in events:
        first_by_id.setdefault(event["id"], event)
    return list(first_by_id.values())
