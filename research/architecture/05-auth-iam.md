# 05 — Auth, IAM, and secrets

One service account is the key to everything Google: **`redacted@example.com`** (client id `112090799024053748575`). Key file: `/srv/nov18/creds/clientco-marketing-key.json` (also `/opt/0-0/sudo-fleet/clientco-marketing-key.json`).

## How it's used (two ways)

1. **As itself (JWT)** → Google Ads, GA4, GTM, and Google Cloud. Mint an RS256 JWT (`iss` = SA email) and exchange at `https://oauth2.googleapis.com/token` for a bearer token. Helper: `python3 /opt/0-0/sudo-fleet/mint_token.py --key <key> --scope <scope>` (needs `pyjwt` **and** `cryptography`).
2. **Impersonating a Workspace user (JWT + domain-wide delegation)** → Google **Drive** read. Add `--impersonate <email>` to the same mint script. Scope `https://www.googleapis.com/auth/drive.readonly`. Impersonate **`redacted@example.com`** (shared-drive admin) for shared drives, or **`redacted@example.com`** for My Drive.

## SA roles on `darpa-pipeline`

| Role | Why |
|---|---|
| `roles/bigquery.dataOwner` | read/write all BigQuery datasets/tables |
| `roles/bigquery.jobUser` | run queries |
| `roles/run.admin` | deploy/update the Cloud Run loaders |
| `roles/cloudscheduler.admin` | manage the hourly schedules |
| `roles/artifactregistry.admin` | push loader images |
| `roles/iam.serviceAccountUser` | run jobs as itself |
| `roles/secretmanager.admin` | read the Meta/Ads secrets |
| `roles/serviceusage.serviceUsageAdmin` | enable APIs |
| `roles/resourcemanager.projectIamAdmin` | grant IAM (self-service for anything missing) |

## Other principals

| Principal | Access |
|---|---|
| `redacted@example.com` | GCP org admin / project owner. Drive via DWD. *(Interactive gcloud auth is at `CLOUDSDK_CONFIG=/home/aidanmcohen.guest/.config/gcloud --account=redacted@example.com`; `/root/gcfg` is stale.)* |
| `redacted@example.com` (and Brian, Suzanne) | `roles/editor` + BigQuery viewer on `darpa-pipeline` (Will: full editor + run/cloudscheduler/logging viewer). |
| `redacted@example.com` | the GA4 export writer (needs BigQuery dataEditor + jobUser). |

## Secrets (Secret Manager, `darpa-pipeline`)

| Secret | Purpose |
|---|---|
| `darpa-meta-token` | Meta system-user token (never expires) |
| `darpa-google-ads-key` | Google Ads SA key |

## Domain-wide delegation (Drive read)

Granted 2026-11-18 with the **single** `drive.readonly` scope ("see everything only"). Covers all shared drives + domain-shared files. Private "My Drive" files need impersonating each user one-by-one. Gmail/Calendar/Sheets/Docs are **not** in this grant. Full detail: `../ga4-ads-ltv-project.md` in memory, or `../README.md`.

## Permanence

Service-account auth does not expire — no re-auth, no clock. Only a deliberate action (deleting the SA or removing it from a platform) kills it.
