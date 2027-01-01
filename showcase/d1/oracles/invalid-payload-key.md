# Oracle note — invalid-payload-key

Label: INVALID. This implementation uses payload representation as the deduplication key, so different IDs with equal payloads can collapse, contrary to REQ-DED-03.
