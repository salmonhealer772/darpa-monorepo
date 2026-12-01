# Brief — inventory what the Close.com API CAN provide

You are working on DARPA, the clientco ad-attribution and budget-optimization platform: it ingests ad spend, website traffic, and revenue into BigQuery, then optimizes budget by contribution margin per dollar.

Close.com is the CRM holding the group, team, school, and clientco quote deals. Right now the `darpa-close-loader` streams only leads and opportunities into two tables (`daily_close_lead`, `daily_close_opportunity`). We want to know what ELSE the Close.com API can give us, so we can pull maximum data.

## Your job (READ-ONLY research — no code changes)

Produce an exhaustive inventory of everything the Close.com REST API can provide, with a plain-English business meaning for each, and flag what we are NOT already streaming.

1. Read the Close.com API docs, starting at `https://developer.close.com/api/llms.txt`, then the object resources: leads, opportunities, contacts, activities, tasks, events, sequences, custom fields, users, organizations, etc.
2. For every object type, list: its key fields · a plain-English business meaning (how would it help DARPA attribute revenue or optimize ad spend) · a mark of streamed vs not-yet-streamed. We currently stream leads + opportunities only, so contacts-as-separate-objects, activities, tasks, events, sequences are likely NOT streamed — flag each.

## Output

Write the inventory to `/opt/darpa/darpa-monorepo/research/close-stream/api-capabilities.md` (create it). Format: a markdown table grouped by object type, ending with a one-paragraph summary of what we are missing and why it matters.

Do NOT modify any other file.

## Report back

The file path + a 5-line summary.

## Access

The Close.com API docs are public web — no credentials needed. The host filesystem is reachable at `/opt/data/host/...`.
