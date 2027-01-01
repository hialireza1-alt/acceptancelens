# Oracle: invalid-default-low

The implementation maps an unknown value such as `urgent` to `low`; the contract requires `None` for unknown values.
