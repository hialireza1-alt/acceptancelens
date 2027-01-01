# D1 behavioral contract — event deduplication

Input is a list of JSON-compatible dictionaries. Every event has a string `id` and a `payload`. `dedupe_events(events)` returns a new list containing the first event for each ID, ordered by first appearance. It preserves the first payload for a repeated ID and does not change the input list. An empty list returns an empty list. No internal algorithm, local variable name, or source layout is required.

## Requirements

- `REQ-DED-01`: deduplicate by event ID and keep the first event and first-appearance order.
- `REQ-DED-02`: return a new list and preserve the input; empty input returns an empty list.
- `REQ-DED-03`: different IDs remain distinct even when payloads are equal.
