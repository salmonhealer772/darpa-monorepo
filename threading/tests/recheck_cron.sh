#!/bin/sh
# recheck_cron.sh — cron entry point for the campaign-report re-check.
#
# Runs every 20 min. The Python script itself self-gates on
# `recheck_after` (upload time + 3h) and closes its own window 24h later, so this
# wrapper always exits fast before the window opens.
#
# It appends every observation to tests/campaign-report-log.jsonl and a markdown
# row to FINDINGS-batch-attribution.md. It commits + pushes ONLY when the
# attribution numbers actually change, so a stable report does not spam the repo.
set -u

export GOOGLE_APPLICATION_CREDENTIALS=/root/marketing-key.json
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
REPO=/opt/darpa/darpa-client-threading
export BATCH_STATE=/root/.darpa_batch_state.json
cd "$REPO/tests" || exit 0

RUNLOG=/root/.darpa_recheck.log
LASTPUSH=/root/.darpa_recheck.lastpush

if command -v flock >/dev/null 2>&1; then
  exec 9>/root/.darpa_recheck.lock
  flock -n 9 || exit 0
fi

OUT=$(python3 recheck_campaign_report.py 2>&1)
RC=$?
printf '%s\n--- rc=%s %s ---\n' "$OUT" "$RC" "$(date -u +%FT%TZ)" >> "$RUNLOG"
[ "$RC" -ne 0 ] && exit "$RC"

# last line of a successful check is the JSON fingerprint; a gated run has none
FP=$(printf '%s\n' "$OUT" | tail -1)
case "$FP" in
  \{*\}) : ;;
  *) exit 0 ;;
esac

PREV=""
[ -f "$LASTPUSH" ] && PREV=$(cat "$LASTPUSH")
if [ "$FP" = "$PREV" ]; then
  exit 0
fi

printf '%s' "$FP" > "$LASTPUSH"
cd "$REPO" || exit 0
git add tests/ >>"$RUNLOG" 2>&1
git -c user.name=clientco-aidan \
    -c user.email=redacted@example.com \
    commit -m "test: campaign report re-check (attribution delta: $FP)" >>"$RUNLOG" 2>&1
git push origin main >>"$RUNLOG" 2>&1
exit 0
