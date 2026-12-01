# Brief — inventory what we CURRENTLY stream from Close.com

You are working on DARPA, the clientco ad-attribution and budget-optimization platform: it ingests ad spend (Google Ads + Meta), website traffic (GA4), and revenue (clientco bookings + Close.com CRM deals) into BigQuery, then shifts ad budget toward whichever campaign earns the most contribution margin per dollar.

Close.com is the CRM holding the group, team, school, and clientco quote deals — the high-ticket revenue that never touches the clientco online calendar. It is loaded by the 5th loader, the `darpa-close-loader` Cloud Run job (project `darpa-pipeline`, region `us-west1`), into two BigQuery tables:
- `darpa-pipeline.darpa.daily_close_lead` (~17 columns)
- `darpa-pipeline.darpa.daily_close_opportunity` (~22 columns)

## Your job (READ-ONLY — modify nothing)

Produce a ground-truth inventory of exactly what we currently stream from Close.com into those two tables, with a plain-English business meaning for every field.

1. Find the ACTUAL loader source code. NOTE: the monorepo at `/opt/darpa/darpa-monorepo/loaders/close/` has ONLY a README.md (no main.py). The real source is in one of:
   - GitHub repo `clientco/darpa-close-loader` (private, archived)
   - the deployed `darpa-close-loader` Cloud Run container image
   - host backup `/srv/darpa-backup-20261128/darpa-close-loader/`
2. Cross-check against the LIVE BigQuery schema (not the README): query `darpa-pipeline.darpa.INFORMATION_SCHEMA.COLUMNS` for both tables, or read the tbls docs in `/opt/darpa/darpa-monorepo/docs/schema/darpa/`.
3. For every field, output one row: **BQ column | Close.com API source field | plain-English business meaning** (what this tells the business, in non-technical terms).

## Output

Write the inventory to `/opt/darpa/darpa-monorepo/research/close-stream/current-stream.md` (create it). Format: a markdown table, ending with a one-paragraph plain-English summary of everything we currently know about a Close.com deal/lead and what it lets DARPA do.

Do NOT modify any other file.

## Report back

The file path + a 5-line summary of what you found.

## Access hints

- Host filesystem: `/opt/data/host/...` maps to the host's `/...` (e.g. `/opt/data/host/opt/darpa/darpa-monorepo/`).
- BigQuery service-account key on the host: `/opt/data/host/home/clientco-aidan/recon-hermes3/sa-key.json`.
