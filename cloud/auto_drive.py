"""
Automatic CV + cover letter packs for good matches (owner, 2026-12-29).

Every job scored 6/10 or higher gets its Drive pack (tailored CV + cover
letter, drive-pack.yml) started automatically, once. Jobs scored 5 or lower
are only built when the owner presses '📁 CV + Cover Letter' on the card.

The cloud Fast Lane calls run_sweep() every cycle, so it covers every path
that scores a job (Fast Lane, scheduled enricher, PC worker).

  * bot_state `setting_drive_auto_min_score` (default 6) is the threshold;
    0 turns the automatic packs off.
  * bot_state `drive_auto_since` is set on the first sweep, so jobs scored
    before this feature existed are not built in a burst.
  * bot_state `drive_auto_built` remembers the job ids already started
    (last 1000), also those started by a button press, so a job is never
    built twice by the automatic path.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import db

MIN_SCORE_KEY = "setting_drive_auto_min_score"
DEFAULT_MIN_SCORE = 6
SINCE_KEY = "drive_auto_since"
BUILT_KEY = "drive_auto_built"
BUILT_MAX = 1000
MAX_PER_SWEEP = 3          # spread bursts (e.g. after a main scan) over cycles
LOOKBACK_HOURS = 24


def _parse(ts):
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def min_score(supa_url: str, supa_key: str) -> int:
    try:
        return int(db.get_config(supa_url, supa_key, MIN_SCORE_KEY, str(DEFAULT_MIN_SCORE))
                   or DEFAULT_MIN_SCORE)
    except (TypeError, ValueError):
        return DEFAULT_MIN_SCORE


def load_built(supa_url: str, supa_key: str) -> list[str]:
    try:
        ids = json.loads(db.get_config(supa_url, supa_key, BUILT_KEY, "[]") or "[]")
        return [str(i) for i in ids] if isinstance(ids, list) else []
    except (TypeError, ValueError):
        return []


def mark_built(supa_url: str, supa_key: str, job_id: str) -> None:
    """Remember a job whose pack was started (also called on button presses)."""
    built = load_built(supa_url, supa_key)
    if job_id and job_id not in built:
        built.append(job_id)
        db.set_config(supa_url, supa_key, BUILT_KEY, json.dumps(built[-BUILT_MAX:]))


def pick_jobs(rows: list[dict], built: set[str], since: datetime, threshold: int,
              max_age_h: float, now: datetime, limit: int = MAX_PER_SWEEP) -> list[str]:
    """Job ids to build now: score >= threshold, collected after `since`,
    posting still fresh (same rule as the Telegram alerts), not built yet."""
    picked: list[str] = []
    for r in sorted(rows, key=lambda r: str(r.get("date_collected") or "")):
        jid = str(r.get("job_id") or "")
        score = r.get("llm_score")
        if not jid or jid in built or score is None or score < threshold:
            continue
        collected = _parse(r.get("date_collected"))
        if not collected or collected < since:
            continue
        posted = _parse(r.get("date_posted"))
        if posted and (now - posted) > timedelta(hours=max_age_h):
            continue
        picked.append(jid)
        if len(picked) >= limit:
            break
    return picked


def run_sweep(supa_url: str, supa_key: str, gh_token: str, log=print) -> int:
    """Start packs for new good matches. Returns the number started."""
    if not (supa_url and supa_key and gh_token):
        return 0
    threshold = min_score(supa_url, supa_key)
    if threshold <= 0:
        return 0
    now = datetime.now(timezone.utc)
    since = _parse(db.get_config(supa_url, supa_key, SINCE_KEY, ""))
    if since is None:
        db.set_config(supa_url, supa_key, SINCE_KEY, now.isoformat())
        log(f"auto CV packs: on for scores >= {threshold} (jobs collected from now)")
        return 0
    try:
        max_age_h = float(db.get_config(supa_url, supa_key,
                                        "setting_alert_max_age_hours", "24") or 24)
    except (TypeError, ValueError):
        max_age_h = 24.0
    cutoff = max(since, now - timedelta(hours=LOOKBACK_HOURS))
    sb = db._get_client(supa_url, supa_key)
    rows = (sb.table("jobs")
              .select("job_id,llm_score,date_collected,date_posted")
              .gte("llm_score", threshold)
              .gte("date_collected", cutoff.isoformat())
              .limit(200).execute().data) or []
    built = load_built(supa_url, supa_key)
    todo = pick_jobs(rows, set(built), since, threshold, max_age_h, now)
    if not todo:
        return 0
    import button_presses
    started = 0
    for jid in todo:
        mark_built(supa_url, supa_key, jid)     # before dispatch: never twice
        if button_presses.start_drive_pack(jid, gh_token):
            started += 1
            log(f"auto CV pack started for job {jid}")
        else:
            log(f"auto CV pack could not start for job {jid}")
    return started
