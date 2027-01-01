# Oracle: invalid-casefold

The implementation accepts `HIGH` and turns it into `high`; the contract says matches are case-sensitive and that differently cased input returns `None`.
