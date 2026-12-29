"""
"📁 CV + Cover Letter" button presses in polling mode (no Telegram webhook).

The bot is not on a webhook, so presses only reach us through getUpdates.
The main scan (worker.py) reads updates only every few hours, so the cloud
Fast Lane calls handle_presses() every cycle (90 s):

  * It only PEEKS at updates (offset=0, nothing is confirmed), so worker.py
    still receives every command and other button exactly as before.
  * Each handled press is remembered in bot_state `drive_button_handled`
    (callback ids, last 300), so the Fast Lane, the cloud worker and later
    peeks never start the same build twice.

drive_ is the current button; cover_/cv_ come from older cards and also
build on demand now (owner, 2026-12-20).
"""

from __future__ import annotations

import json
import os
import re

import requests

import db
import telegram_notify as tg

HANDLED_KEY = "drive_button_handled"
HANDLED_MAX = 300
PREFIXES = ("drive_", "cover_", "cv_")
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,56}")
DEFAULT_REPO = "mohamedkhalaf0045-stack/job-alert"


def job_id_of(data: str) -> str:
    """'drive_123' -> '123' for the creation buttons, else ''."""
    if not data.startswith(PREFIXES):
        return ""
    job_id = data.split("_", 1)[1]
    return job_id if _JOB_ID.fullmatch(job_id) else ""


def start_drive_pack(job_id: str, gh_token: str, repo: str = "") -> bool:
    """Dispatch drive-pack.yml (tailored CV + cover letter) for this job."""
    repo = repo or os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPO
    if not gh_token or not _JOB_ID.fullmatch(job_id or ""):
        return False
    try:
        resp = requests.post(
            f"https://api.github.com/repos/{repo}/actions/workflows/drive-pack.yml/dispatches",
            headers={"Authorization": f"Bearer {gh_token}",
                     "Accept": "application/vnd.github+json"},
            json={"ref": "main", "inputs": {"job_id": job_id}},
            timeout=20,
        )
        return resp.status_code == 204
    except requests.RequestException:
        return False


def load_handled(supa_url: str, supa_key: str) -> list[str]:
    try:
        raw = db.get_config(supa_url, supa_key, HANDLED_KEY, "[]")
        ids = json.loads(raw or "[]")
        return [str(i) for i in ids] if isinstance(ids, list) else []
    except Exception:
        return []


def save_handled(supa_url: str, supa_key: str, ids: list[str]) -> None:
    try:
        db.set_config(supa_url, supa_key, HANDLED_KEY, json.dumps(ids[-HANDLED_MAX:]))
    except Exception:
        pass


def respond(tg_token: str, cb: dict, job_id: str, started: bool) -> None:
    tg.answer_callback_query(
        tg_token, cb["callback_query_id"],
        text="📁 Creating CV + cover letter…" if started else "Could not start it")
    tg.send_message(
        tg_token, cb["chat_id"],
        "📁 Creating your tailored CV + cover letter for this job. "
        "They arrive in 2-4 minutes." if started else
        "📁 Could not start the CV + cover letter build (GitHub refused). "
        "Run 'Drive Pack' from the Actions tab with job id " + job_id + ".")


def handle_presses(supa_url: str, supa_key: str, tg_token: str, gh_token: str,
                   log=print) -> int:
    """Peek at pending updates and start a build for each new press.
    Returns the number of builds started."""
    if not (supa_url and supa_key and tg_token and gh_token):
        return 0
    presses = [cb for cb in tg.extract_callbacks(tg.get_updates(tg_token, offset=0, limit=100))
               if job_id_of(cb["data"])]
    if not presses:
        return 0
    handled = load_handled(supa_url, supa_key)
    started_n = 0
    for cb in presses:
        if cb["callback_query_id"] in handled:
            continue
        job_id = job_id_of(cb["data"])
        handled.append(cb["callback_query_id"])
        save_handled(supa_url, supa_key, handled)   # before dispatch: never twice
        started = start_drive_pack(job_id, gh_token)
        if started:
            try:   # the automatic path (auto_drive) must not build it again
                import auto_drive
                auto_drive.mark_built(supa_url, supa_key, job_id)
            except Exception:
                pass
        respond(tg_token, cb, job_id, started)
        started_n += int(started)
        log(f"CV + cover letter button: job {job_id} -> {'started' if started else 'NOT started'}")
    return started_n
