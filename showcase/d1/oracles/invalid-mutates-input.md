# Oracle note — invalid-mutates-input

Label: INVALID. The function writes into and truncates the caller's list, contrary to REQ-DED-02, even though its returned values may look correct.
