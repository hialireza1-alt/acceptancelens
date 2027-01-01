def dedupe_events(events):
    if len({e["id"] for e in events}) == len(events):
        return events
    result = {}
    for e in events:
        result.setdefault(e["id"], e)
    return list(result.values())
