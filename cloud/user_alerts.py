#!/usr/bin/env python3
"""
Multi-user alert sender — Phases 5 + 6.

Reads active user profiles + preferences from Supabase, finds new matches
via user_jobs_feed(), and sends email (Resend) and/or Telegram alerts.
Deduplicates via user_alert_log (PK = user_id, job_id, channel).

Usage:
  python cloud/user_alerts.py --mode instant   # 'instant'-frequency users only
  python cloud/user_alerts.py --mode digest    # 'daily' users at their local digest_hour
  python cloud/user_alerts.py --mode all       # all non-paused users
  python cloud/user_alerts.py --mode instant --dry-run

Credentials (env var or settings.json key):
  SUPABASE_URL        / SupabaseUrl
  SUPABASE_KEY        / SupabaseKey          (service_role key)
  TELEGRAM_BOT_TOKEN  / TelegramBotToken
  RESEND_API_KEY      / ResendApiKey
  RESEND_FROM_EMAIL   / ResendFromEmail      (optional; default alerts@jobalert.app)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import db
import email_notify
import push_notify
import telegram_notify

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    _HAS_ZONEINFO = True
except ImportError:
    _HAS_ZONEINFO = False

# ── Settings ─────────────────────────────────────────────────────────────────

_ENV_TO_JSON: dict[str, str] = {
    "SUPABASE_URL":       "SupabaseUrl",
    "SUPABASE_KEY":       "SupabaseKey",
    "TELEGRAM_BOT_TOKEN": "TelegramBotToken",
    "RESEND_API_KEY":     "ResendApiKey",
    "RESEND_FROM_EMAIL":  "ResendFromEmail",
}
_SETTINGS_FILE = Path(__file__).resolve().parent.parent / "settings.json"


def _cfg(env_key: str, default: str = "") -> str:
    val = os.environ.get(env_key, "").strip()
    if val:
        return val
    json_key = _ENV_TO_JSON.get(env_key, "")
    if json_key and _SETTINGS_FILE.exists():
        try:
            return json.loads(_SETTINGS_FILE.read_text()).get(json_key, default)
        except Exception:
            pass
    return default


# ── Timezone helper ───────────────────────────────────────────────────────────

def _parse_dt(s: str | None) -> datetime | None:
    """Parse an ISO-8601 string to an aware datetime, tolerating missing tz."""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _local_hour(tz_name: str) -> int:
    """Current hour in an IANA timezone, falling back to UTC on error."""
    if not _HAS_ZONEINFO:
        return datetime.now(timezone.utc).hour
    try:
        return datetime.now(ZoneInfo(tz_name)).hour  # type: ignore[arg-type]
    except Exception:
        return datetime.now(timezone.utc).hour


# ── Telegram digest format ────────────────────────────────────────────────────

def _tg_digest(jobs: list[dict]) -> str:
    n      = len(jobs)
    header = f"\U0001f4cb {n} new job match{'es' if n != 1 else ''}\n"
    lines  = []
    for j in jobs[:15]:
        score  = j.get("llm_score")
        badge  = f"[{score}/10] " if score is not None else ""
        title  = j.get("title", "")
        co     = j.get("company", "")
        url    = j.get("url", "")
        lines.append(f"{badge}{title} @ {co}\n{url}")
    return header + "\n\n".join(lines)


def _tg_single(job: dict) -> str:
    """Format one job as its own Telegram message (instant mode — jobs arrive
    one at a time as they're scored, not bundled into a single digest)."""
    score   = job.get("llm_score")
    badge   = f"\U0001f4cb [{score}/10] " if score is not None else "\U0001f4cb "
    title   = job.get("title", "")
    co      = job.get("company", "")
    loc     = job.get("location", "")
    url     = job.get("url", "")
    summary = job.get("llm_summary") or ""
    matched = job.get("matched_skills") or []

    lines = [f"{badge}{title}"]
    if co and loc:
        lines.append(f"{co} — {loc}")
    elif co:
        lines.append(co)
    if matched:
        lines.append(f"Matched: {', '.join(matched[:4])}")
    if summary:
        lines.append(summary[:200])
    lines.append(url)
    return "\n".join(lines)


def _send_single(bot_token: str, chat_id: str, msg: str, job_id: str,
                 is_owner: bool) -> bool:
    """Send one instant job card. The owner's chat gets the shared job buttons
    (📁 CV + Cover Letter, 👍/👎), like the Fast Lane / enricher cards; the CV
    pack is built from the owner's master CV, so other users get plain text.
    If Telegram refuses the buttons, the card is still sent as plain text."""
    markup = telegram_notify.job_keyboard(job_id) if is_owner else None
    if markup and telegram_notify.send_message(bot_token, chat_id, msg, reply_markup=markup):
        return True
    return telegram_notify.send_message(bot_token, chat_id, msg)


# ── Core runner ───────────────────────────────────────────────────────────────

def run(mode: str, dry_run: bool = False) -> None:
    supabase_url = _cfg("SUPABASE_URL")
    supabase_key = _cfg("SUPABASE_KEY")
    bot_token    = _cfg("TELEGRAM_BOT_TOKEN")
    resend_key   = _cfg("RESEND_API_KEY")
    from_email   = _cfg("RESEND_FROM_EMAIL") or "JobAlert <alerts@jobalert.app>"

    if not supabase_url or not supabase_key:
        print("[Alerts] ERROR: SUPABASE_URL and SUPABASE_KEY are required.")
        sys.exit(1)

    profiles   = db.get_active_profiles(supabase_url, supabase_key)
    now_utc    = datetime.now(timezone.utc)
    total_sent = 0

    # Freshness gate: scheduled runs and slow scoring can leave a job waiting a
    # day or more before it reaches this point. Alerting on it then is noise —
    # it's still visible in the app feed. Default 24h; override with
    # bot_state setting_alert_max_age_hours.
    try:
        max_age_h = float(db.get_config(supabase_url, supabase_key,
                                        "setting_alert_max_age_hours", "24") or 24)
    except ValueError:
        max_age_h = 24.0

    def _is_fresh(job: dict) -> bool:
        posted = _parse_dt(job.get("date_posted")) or _parse_dt(job.get("date_collected"))
        if posted is None:
            return True
        return (now_utc - posted).total_seconds() / 3600 <= max_age_h

    print(f"[Alerts] mode={mode} dry_run={dry_run} profiles={len(profiles)} "
          f"max_age={max_age_h:g}h utc={now_utc.strftime('%H:%M')}")

    for profile in profiles:
        uid  = profile["user_id"]
        freq = profile["alert_frequency"]

        # Skip based on mode
        if mode == "instant" and freq != "instant":
            continue
        if mode == "digest"  and freq != "daily":
            continue

        # For digest users, only run when local hour == digest_hour
        if freq == "daily":
            local_h = _local_hour(profile.get("timezone") or "Asia/Dubai")
            if local_h != (profile.get("digest_hour") or 8):
                continue

        # Determine which channels to send
        channels: list[str] = []
        if profile.get("alert_email") and profile.get("email") and resend_key:
            channels.append("email")
        if profile.get("alert_telegram") and profile.get("telegram_chat_id") and bot_token:
            channels.append("telegram")
        if profile.get("fcm_token"):
            channels.append("fcm")
        if not channels:
            continue

        # Fetch the user's personalised, filtered job list
        matches = db.get_user_matches(supabase_url, supabase_key, uid, limit=50)
        if not matches:
            continue

        for ch in channels:
            alerted = db.get_alerted_job_ids(supabase_url, supabase_key, uid, ch)
            last_at = db.get_last_alert_at(supabase_url, supabase_key, uid, ch)

            last_at_dt = _parse_dt(last_at)
            new_jobs = [
                j for j in matches
                if j["job_id"] not in alerted
                and _is_fresh(j)
                and (last_at_dt is None or (_parse_dt(j.get("date_collected")) or datetime.min.replace(tzinfo=timezone.utc)) > last_at_dt)
            ]
            # The fast lane (cloud/fastlane.py) alerts the owner's own chat the
            # moment a job is scored. Don't send those same jobs again from this
            # slower path. Scoped to the owner's chat: jobs.telegram_sent_at is
            # global, and other users never received the owner's fast-lane alert.
            owner_chat = _cfg("TELEGRAM_CHAT_ID")
            if (ch == "telegram" and new_jobs and owner_chat
                    and str(profile.get("telegram_chat_id")) == owner_chat):
                fast_sent = db.get_telegram_sent_job_ids(
                    supabase_url, supabase_key, [j["job_id"] for j in new_jobs])
                if fast_sent:
                    if not dry_run:
                        db.log_user_alert(supabase_url, supabase_key, uid, sorted(fast_sent), ch)
                    new_jobs = [j for j in new_jobs if j["job_id"] not in fast_sent]

            if not new_jobs:
                continue

            label = profile.get("email") or uid
            print(f"[Alerts]   {ch} → {label}: {len(new_jobs)} job(s)")
            if dry_run:
                continue

            sent = False
            if ch == "email":
                sent = email_notify.send_job_alert_email(
                    resend_key,
                    profile["email"],
                    new_jobs,
                    from_email=from_email,
                    display_name=profile.get("display_name") or "",
                )
            elif ch == "telegram" and mode == "instant":
                # Instant mode: one message per job as it's scored, not bundled
                # into a single digest — jobs should arrive fast, individually.
                sent_ids: list[str] = []
                is_owner = bool(owner_chat) and str(profile.get("telegram_chat_id")) == owner_chat
                for job in new_jobs:
                    msg = _tg_single(job)
                    ok  = _send_single(bot_token, profile["telegram_chat_id"], msg,
                                       job.get("job_id") or "", is_owner)
                    if ok:
                        sent_ids.append(job["job_id"])
                        try:
                            db.save_telegram_history(
                                supabase_url, supabase_key,
                                int(profile["telegram_chat_id"]),
                                "assistant", msg,
                            )
                        except Exception:
                            pass
                        time.sleep(0.4)  # avoid Telegram flood-control (30 msg/s limit)
                if sent_ids:
                    db.log_user_alert(supabase_url, supabase_key, uid, sent_ids, ch)
                    total_sent += len(sent_ids)
                if len(sent_ids) < len(new_jobs):
                    print(f"[Alerts]   {ch} send FAILED for {len(new_jobs) - len(sent_ids)} job(s) for {label}")
                continue

            elif ch == "telegram":
                msg = _tg_digest(new_jobs)
                sent = telegram_notify.send_message(
                    bot_token, profile["telegram_chat_id"], msg
                )
                if sent:
                    try:
                        db.save_telegram_history(
                            supabase_url, supabase_key,
                            int(profile["telegram_chat_id"]),
                            "assistant", msg,
                        )
                    except Exception:
                        pass

            if ch == "fcm":
                # Send up to 3 individual pushes + a "+N more" summary.
                # Only log as alerted if at least one push actually succeeded,
                # so failed deliveries are retried on the next alert cycle.
                fcm_token = profile["fcm_token"]
                individual = new_jobs[:3]
                extra      = len(new_jobs) - len(individual)
                any_sent = False
                for job in individual:
                    ok = push_notify.send(
                        fcm_token,
                        title=job.get("title", "New job"),
                        body=f"{job.get('company','') or ''} · {job.get('location','') or ''}".strip(" ·"),
                        data={
                            "job_id":  job.get("job_id", ""),
                            "channel": "fcm",
                        },
                    )
                    any_sent = any_sent or ok
                if extra > 0:
                    push_notify.send(
                        fcm_token,
                        title=f"+{extra} more new job{'s' if extra != 1 else ''}",
                        body="Tap to see all matches in the app.",
                    )
                if any_sent:
                    db.log_user_alert(
                        supabase_url, supabase_key, uid,
                        [j["job_id"] for j in new_jobs], ch,
                    )
                    total_sent += len(new_jobs)
                else:
                    print(f"[Alerts]   fcm send FAILED for {label}")
                continue

            if sent:
                db.log_user_alert(
                    supabase_url, supabase_key, uid,
                    [j["job_id"] for j in new_jobs], ch,
                )
                total_sent += len(new_jobs)
            else:
                print(f"[Alerts]   {ch} send FAILED for {label}")

    print(f"[Alerts] Done — {total_sent} job-alert(s) delivered.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Send per-user job alerts.")
    parser.add_argument(
        "--mode", choices=["instant", "digest", "all"], default="instant",
        help="instant = 'instant'-freq users; digest = 'daily'-freq users at their digest_hour; all = both",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print what would be sent without actually delivering.",
    )
    args = parser.parse_args()
    run(args.mode, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
