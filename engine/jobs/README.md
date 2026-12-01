# Engine jobs

Two Cloud Run jobs (darpa-pipeline, us-west1) — one directory each, self-contained
(README + Dockerfile + main.py). Both share the library code in `engine/src/`.

| job | dir | trigger | shadow? |
|---|---|---|---|
| darpa-mmm-learn | mmm-learn/ | bi-weekly | — |
| darpa-mmm-act | mmm-act/ | weekly | YES (apply step shadows by default) |

`darpa-mmm-act` runs the four engine steps **in sequence, in one container**:
`builder → decide → apply → eval` (see `mmm-act/README.md`).

All STUBS as of 2026-11-29 — see `engine/architecture/` before implementing.
