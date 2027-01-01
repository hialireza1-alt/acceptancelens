# Oracle note — valid-set-loop

Label: VALID. This implementation adds an ID to a seen set only on its first occurrence and appends that original event once. Iteration order preserves first appearance; no input assignment is made. This rationale follows the written contract, independently of either test suite.
