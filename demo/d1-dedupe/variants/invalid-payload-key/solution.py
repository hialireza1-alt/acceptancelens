def dedupe_events(events):
    first_by_payload = {}
    for event in events:
        first_by_payload.setdefault(repr(event["payload"]), event)
    return list(first_by_payload.values())
