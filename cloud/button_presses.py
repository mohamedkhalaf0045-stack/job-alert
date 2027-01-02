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
build on demand now (owner, 2026-12-20). email_ is the "Email" button on
LinkedIn post cards (linkedin_posts.py): it drafts a Gmail email to the
address in the post with a tailored CV attached (drive_pack.py --email).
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
PREFIXES = ("drive_", "cover_", "cv_", "email_")
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,56}")
DEFAULT_REPO = "mohamedkhalaf0045-stack/job-alert"


def job_id_of(data: str) -> str:
    """'drive_123' -> '123' for the creation buttons, else ''."""
    if not data.startswith(PREFIXES):
        return ""
    job_id = data.split("_", 1)[1]
    return job_id if _JOB_ID.fullmatch(job_id) else ""


def mode_of(data: str) -> str:
    """'email' for the Email button, else 'pack' (CV + cover letter)."""
    return "email" if (data or "").startswith("email_") else "pack"


def start_drive_pack(job_id: str, gh_token: str, repo: str = "", mode: str = "pack") -> bool:
    """Dispatch drive-pack.yml for this job: the Drive pack, or with
    mode='email' a Gmail draft with the tailored CV attached."""
    repo = repo or os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPO
    if not gh_token or not _JOB_ID.fullmatch(job_id or ""):
        return False
    inputs = {"job_id": job_id}
    if mode == "email":
        inputs["mode"] = "email"
    try:
        resp = requests.post(
            f"https://api.github.com/repos/{repo}/actions/workflows/drive-pack.yml/dispatches",
            headers={"Authorization": f"Bearer {gh_token}",
                     "Accept": "application/vnd.github+json"},
            json={"ref": "main", "inputs": inputs},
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


def respond(tg_token: str, cb: dict, job_id: str, started: bool, mode: str = "pack") -> None:
    if mode == "email":
        tg.answer_callback_query(
            tg_token, cb["callback_query_id"],
            text="\u2709\ufe0f Drafting the email\u2026" if started else "Could not start it")
        tg.send_message(
            tg_token, cb["chat_id"],
            "\u2709\ufe0f Tailoring your CV and drafting the email for this post. "
            "The Gmail draft is ready in 2-4 minutes (it is never sent)." if started else
            "\u2709\ufe0f Could not start the email draft (GitHub refused). "
            "Run 'Drive Pack' from the Actions tab with job id " + job_id + " and mode email.")
        return
    tg.answer_callback_query(
        tg_token, cb["callback_query_id"],
        text="📁 Creating CV + cover letter…" if started else "Could not start it")
    tg.send_message(
        tg_token, cb["chat_id"],
        "📁 Creating your tailored CV + cover letter for this job. "
        "They arrive in 2-4 minutes." if started else
        "📁 Could not start the CV + cover letter build (GitHub refused). "
        "Run 'Drive Pack' from the Actions tab with job id " + job_id + ".")


IMPROVER_PREFIXES = ("impok_", "impno_")


def handle_improver(supa_url: str, supa_key: str, tg_token: str, callbacks: list[dict],
                    log=print) -> int:
    """Approve / Skip presses on the daily Improver shortlist (improver.py).
    Uses the same handled-ids list, so no press is applied twice."""
    presses = [cb for cb in callbacks if cb["data"].startswith(IMPROVER_PREFIXES)]
    if not presses:
        return 0
    handled = load_handled(supa_url, supa_key)
    n = 0
    for cb in presses:
        if cb["callback_query_id"] in handled:
            continue
        handled.append(cb["callback_query_id"])
        save_handled(supa_url, supa_key, handled)
        try:
            import improver
            improver.handle_press(supa_url, supa_key, tg_token, cb)
            n += 1
            log(f"Improver button: {cb['data'][:6]} handled")
        except Exception as exc:
            log(f"Improver button failed: {type(exc).__name__}")
    return n


def handle_presses(supa_url: str, supa_key: str, tg_token: str, gh_token: str,
                   log=print) -> int:
    """Peek at pending updates and start a build for each new press.
    Returns the number of builds started."""
    if not (supa_url and supa_key and tg_token and gh_token):
        return 0
    callbacks = tg.extract_callbacks(tg.get_updates(tg_token, offset=0, limit=100))
    handle_improver(supa_url, supa_key, tg_token, callbacks, log)
    presses = [cb for cb in callbacks if job_id_of(cb["data"])]
    if not presses:
        return 0
    handled = load_handled(supa_url, supa_key)
    started_n = 0
    for cb in presses:
        if cb["callback_query_id"] in handled:
            continue
        job_id = job_id_of(cb["data"])
        mode = mode_of(cb["data"])
        handled.append(cb["callback_query_id"])
        save_handled(supa_url, supa_key, handled)   # before dispatch: never twice
        started = start_drive_pack(job_id, gh_token, mode=mode)
        if started and mode == "pack":
            try:   # the automatic path (auto_drive) must not build it again
                import auto_drive
                auto_drive.mark_built(supa_url, supa_key, job_id)
            except Exception:
                pass
        respond(tg_token, cb, job_id, started, mode)
        started_n += int(started)
        what = "Email button" if mode == "email" else "CV + cover letter button"
        log(f"{what}: job {job_id} -> {'started' if started else 'NOT started'}")
    return started_n
