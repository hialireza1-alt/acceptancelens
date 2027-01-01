# D2 behavioral contract — bounded task handoff routing

`route_handoff(task_id, destination_id, allowed_destinations)` accepts non-empty string task and destination IDs and a collection of allowed destination IDs. It returns `(task_id, destination_id)` when the destination is supported, and `None` when the destination is not supported. The returned task ID must equal the input task ID. No internal representation or lookup method is required.

## Requirements

- `REQ-ROUTE-01`: reject destinations absent from the allowed destination collection.
- `REQ-ROUTE-02`: preserve the exact input task ID on an accepted handoff.
