# Dependencies and licenses

The product directly depends on pinned pytest 9.2.0. The rest of the audited runtime is Python's standard library. `requirements.txt` records the direct dependency; `requirements.lock` pins the full verified installation used for the candidate.

| Package | Pinned version | Role | Declared license |
|---|---:|---|---|
| pytest | 9.2.0 | Suite execution, JUnit XML, public exit-code enum | MIT |
| iniconfig | 2.3.1 | pytest transitive dependency | MIT |
| packaging | 26.4 | pytest transitive dependency | Apache-2.0 OR BSD-2-Clause |
| pluggy | 1.7.0 | pytest transitive plug-in infrastructure | MIT |
| Pygments | 2.21.1 | pytest transitive terminal formatting | BSD-2-Clause |

The versions and metadata were checked in the task-local environment on 2026-12-31. These are permissive licenses; no third-party implementation code is vendored. `mutmut` was reviewed but not installed or used. The project itself is MIT-licensed.
