def dedupe_events(events):
    return [event for i,event in enumerate(events) if not any(prev["id"] == event["id"] for prev in events[:i])]
