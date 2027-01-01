def dedupe_events(events):
    seen = set()
    write_at = 0
    for event in events:
        if event["id"] not in seen:
            seen.add(event["id"])
            events[write_at] = event
            write_at += 1
    del events[write_at:]
    return events
