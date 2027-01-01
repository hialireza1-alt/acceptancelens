def dedupe_events(events):
    last_by_id = {}
    for event in events:
        last_by_id[event["id"]] = event
    return list(last_by_id.values())
