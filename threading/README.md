# darpa-client-threading

**One system, one job:** identity resolution. Write a **tag — a variable in our database — that attaches a web user (`user_pseudo_id`) to the clientco booking or Close.com deal that person made.**

```
GTM tag on the lead form → email_hash + client_id → thread-capture endpoint → darpa.thread_capture
        →  join hash(email) = email_hash  →  user_pseudo_id → gclid → campaign  →  darpa.thread_map (the tag)
```

The tag lives in our BigQuery (`darpa.thread_map`). Close is threaded; clientco is blocked on its SPA (see `run-job/SYSTEM-DESIGN.md` §5) and gets campaign-attribution until then.

## Pieces

| dir | what it is |
|---|---|
| `infra/gtm-capture/` | the capture tag (email + client_id at form submit) |
| `infra/compliance/` | the hashing spec |
| `run-job/` | the job: join → `thread_map` |
| `tests/` | end-to-end tests |

## Reference
`clientco/darpa-research` → `attribution-matching.md` + `nov21-TRACKING-MATRIX.md`.
