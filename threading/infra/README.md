# infra/ — the pieces of the system

| dir | role |
|---|---|
| `gtm-capture/` | the capture tag — email + `client_id` at form submit, POSTed to the endpoint |
| `thread-capture/` | the first-party endpoint + `darpa.thread_capture` table |
| `compliance/` | the hashing spec (the bridge hash) |
| `google-data-manager/` | (secondary) campaign-attribution upload |
| `meta-capi/` | (secondary) campaign-attribution upload |
