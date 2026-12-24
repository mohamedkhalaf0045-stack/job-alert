#!/usr/bin/env bash
# Starts the main scan (job-alert.yml) when the newest run is older than
# MAX_AGE_H hours (default 6) and none is queued or running. GitHub often skips
# the scan's */5 cron for many hours. Never fails: any error just exits 0.
# Needs GH_TOKEN, GITHUB_REPOSITORY and GITHUB_REF_NAME (set in Actions).
max_age_h="${MAX_AGE_H:-6}"
runs=$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/job-alert.yml/runs?per_page=10") || exit 0
busy=$(echo "$runs" | jq '[.workflow_runs[] | select(.status != "completed")] | length') || exit 0
last=$(echo "$runs" | jq -r '.workflow_runs[0].created_at // empty') || exit 0
if [ "$busy" != "0" ]; then echo "Main scan already queued/running"; exit 0; fi
age_h=999
if [ -n "$last" ]; then age_h=$(( ( $(date -u +%s) - $(date -u -d "$last" +%s) ) / 3600 )); fi
echo "Last main scan: ${last:-none} (${age_h}h ago)"
if [ "$age_h" -ge "$max_age_h" ]; then
  gh workflow run job-alert.yml --repo "$GITHUB_REPOSITORY" --ref "$GITHUB_REF_NAME" && echo "Started main scan"
fi
exit 0
