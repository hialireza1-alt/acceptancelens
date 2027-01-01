# Example Contract: Priority Resolver

`resolve_priority(value)` returns the exact input string for `low`, `normal`, or `high`. It returns `None` for every other input. The match is case-sensitive. It must not rewrite or default unknown values.

Requirements:

- `REQ-PRIO-01`: preserve all three allowed values exactly.
- `REQ-PRIO-02`: return `None` for unknown and differently cased values.
