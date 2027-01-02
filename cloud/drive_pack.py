"""
Drive pack: one Google Drive folder per job with a tailored CV and a cover letter.

Triggered by the "📁 CV + Cover Letter" button on Telegram job cards
(drive-pack.yml workflow). Steps:

  1. Load the job (title, company, description) and the private master CV.
  2. Tailor the CV with cv_builder (reorder only, no invented facts) and print
     it to an A4 PDF.
  3. Write a cover letter with Groq from the master CV facts only; a letter
     that adds numbers not found in the CV or the job post is rejected.
  4. Send both to the owner's Apps Script web app (apps_script/JobFolders.gs),
     which creates  "Job Applications/<Company> - <Title> (<date>)"  and saves
     the CV PDF, the cover letter as a Google Doc, and the job description.
  5. Reply in Telegram with the folder link. If Drive is not connected or the
     upload fails, send the CV PDF and the letter straight to the chat instead.

With --email (the "Email" button on LinkedIn post cards) it instead drafts
a Gmail email to the address shown in the post, with a tailored CV attached
(bullets reworded for the post's keywords, see cv_builder reword=True). The
Apps Script only creates a DRAFT; nothing is ever sent.

Public repo: logs never print CV, letter or email text, or the address.

Env: SUPABASE_URL, SUPABASE_KEY (service role), GROQ_API_KEY,
     DRIVE_WEBAPP_URL, DRIVE_UPLOAD_TOKEN, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone

import requests

_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _DIR)

import cv_builder  # noqa: E402
import db  # noqa: E402
import telegram_notify as tg  # noqa: E402

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "openai/gpt-oss-120b"
# Separate free-tier limits per model: when the big model is out of quota
# (the enricher uses it all day), the letter falls back to the smaller one.
GROQ_FALLBACK_MODELS = ("openai/gpt-oss-20b",)
ROOT_FOLDER = "Job Applications"


def _log(msg: str) -> None:
    print(f"[drive_pack] {msg}", flush=True)


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip().strip("\ufeff")


# ── Names ──────────────────────────────────────────────────────────────────────

def clean_name(text: str, max_len: int = 60) -> str:
    """Drive-safe name part: no slashes or control chars, single spaces."""
    text = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip(" .-")
    return text[:max_len].strip()


def folder_name(job: dict, today: str | None = None) -> str:
    """e.g. 'Acme Corp - IT Support Engineer (2026-12-20)'."""
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    company = clean_name(job.get("company") or "", 50) or "Company"
    title = clean_name(job.get("title") or "", 60) or "Job"
    return f"{company} - {title} ({today})"


# ── Cover letter ───────────────────────────────────────────────────────────────

def _cv_facts(master: dict) -> str:
    """Plain-text CV for the letter prompt (only what the master CV says)."""
    lines = [f"Name: {master.get('name', '')}", f"Headline: {master.get('headline', '')}",
             f"Summary: {master.get('summary', '')}"]
    for g in master.get("skills") or []:
        lines.append(f"Skills - {g.get('category', '')}: {', '.join(g.get('items') or [])}")
    for x in master.get("experience") or []:
        lines.append(f"Experience: {x.get('title', '')} at {x.get('company', '')} ({x.get('dates', '')})")
        lines += [f"  - {b}" for b in x.get("bullets") or []]
    for ed in master.get("education") or []:
        lines.append(f"Education: {ed.get('degree', '')} {ed.get('school', '')}".strip())
    if master.get("certifications"):
        lines.append("Certifications: " + "; ".join(master["certifications"]))
    if master.get("languages"):
        lines.append(f"Languages: {master['languages']}")
    return "\n".join(lines)


def build_letter_prompt(master: dict, job: dict) -> str:
    return (
        "Write the body of a cover letter for this candidate and job.\n"
        "Rules:\n"
        "- 3 or 4 short paragraphs, 220-320 words in total.\n"
        "- Paragraph 1: the role and company by name, and why the candidate fits.\n"
        "- Middle: the candidate's most relevant experience and skills for THIS job, "
        "with concrete examples taken only from the CV.\n"
        "- Last: a confident close asking for an interview.\n"
        "- Use ONLY facts from the CV. Do not invent employers, tools, certificates, "
        "years, numbers or achievements. If the job asks for something the CV lacks, "
        "do not claim it.\n"
        "- Plain text. No greeting line, no sign-off, no placeholders like [Company], "
        "no markdown.\n\n"
        f"CANDIDATE CV:\n{_cv_facts(master)}\n\n"
        f"JOB TITLE: {job.get('title', '')}\nCOMPANY: {job.get('company', '')}\n"
        f"LOCATION: {job.get('location', '')}\n"
        f"JOB DESCRIPTION:\n{(job.get('description') or '(not available)')[:4000]}\n"
    )


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", (text or "").replace(",", "")))


def clean_letter(text: str) -> str:
    """Strip preambles, greetings, sign-offs and markdown the model may add."""
    text = (text or "").strip()
    text = re.sub(r"^\s*(here\s+is|here'?s|below\s+is)\b[^\n]{0,160}:\s*\n+", "", text,
                  count=1, flags=re.I)
    text = re.sub(r"^\s*dear\b[^\n]*\n+", "", text, count=1, flags=re.I)
    text = re.sub(r"\n+\s*(sincerely|regards|best regards|kind regards|yours)\b.*$", "",
                  text, flags=re.I | re.S)
    text = text.replace("**", "").replace("__", "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def letter_problem(letter: str, master: dict, job: dict) -> str:
    """'' if the letter is usable, else a short reason (safe to log: no letter text)."""
    if len(letter) < 300:
        return f"too short ({len(letter)} chars)"
    if re.search(r"\[[^\]]{2,40}\]", letter):
        return "contains a [placeholder]"
    allowed = _numbers(json.dumps(master, ensure_ascii=False)) | _numbers(
        f"{job.get('description', '')} {job.get('title', '')} {job.get('company', '')}")
    extra = sorted(_numbers(letter) - allowed)
    return f"numbers not in CV or job post: {', '.join(extra[:5])}" if extra else ""


def letter_is_safe(letter: str, master: dict, job: dict) -> bool:
    """Reject letters that are empty, contain placeholders, or add numbers
    that are in neither the CV nor the job post."""
    return not letter_problem(letter, master, job)


MAX_RATE_WAIT = 65   # Groq free tier: per-minute token limit resets within a minute


def _rate_wait(resp) -> float:
    """Seconds to wait after a 429, or 0 if it is a long (e.g. daily) limit."""
    try:
        wait = float(resp.headers.get("retry-after") or 20)
    except (TypeError, ValueError):
        wait = 20.0
    return wait + 1 if wait <= MAX_RATE_WAIT else 0


def write_letter_body(master: dict, job: dict, groq_key: str, tries: int = 3,
                      sleep=None, models=None, prompt: str = "") -> str:
    """Letter body from Groq, or '' if Groq is unavailable or every try is unsafe.

    A short 429 (per-minute limit, usually right after the CV tailoring call)
    waits and retries; a long one (daily quota) moves to the next model.
    """
    import time
    sleep = sleep or time.sleep
    if not groq_key:
        return ""
    for model in models or (GROQ_MODEL,) + GROQ_FALLBACK_MODELS:
        for attempt in range(1, tries + 1):
            try:
                resp = requests.post(
                    GROQ_URL,
                    headers={"Authorization": f"Bearer {groq_key}",
                             "Content-Type": "application/json"},
                    # gpt-oss models reason first; low effort + room for the
                    # answer, or gpt-oss-20b often returns an empty letter
                    json={"model": model, "temperature": 0.4, "reasoning_effort": "low",
                          "max_completion_tokens": 4096,
                          "messages": [{"role": "user",
                                        "content": prompt or build_letter_prompt(master, job)}]},
                    timeout=90,
                )
                if resp.status_code == 429:
                    wait = _rate_wait(resp)
                    if not wait:
                        _log(f"{model}: quota used up (retry-after "
                             f"{resp.headers.get('retry-after', '?')}s), trying next model")
                        break
                    if attempt < tries:
                        _log(f"{model}: rate limit, waiting {wait:.0f}s (try {attempt})")
                        sleep(wait)
                    continue
                if resp.status_code != 200:
                    _log(f"{model}: HTTP {resp.status_code} (try {attempt})")
                    if resp.status_code in (400, 404):   # model not available
                        break
                    continue
                body = clean_letter(resp.json()["choices"][0]["message"]["content"])
            except Exception as exc:
                _log(f"{model}: error (try {attempt}): {type(exc).__name__}")
                continue
            problem = letter_problem(body, master, job)
            if not problem:
                _log(f"letter written with {model}")
                return body
            _log(f"{model}: letter rejected ({problem}) (try {attempt})")
    return ""


def build_email_prompt(master: dict, job: dict) -> str:
    return (
        "Write the body of a short job application email for this candidate, replying "
        "to a LinkedIn hiring post.\n"
        "Rules:\n"
        "- 2 or 3 short paragraphs, 120-180 words in total.\n"
        "- Say which role the candidate is applying for (and the company if the post names it).\n"
        "- Give the 2 or 3 most relevant strengths for THIS post, taken only from the CV.\n"
        "- Mention that the CV is attached and ask for a call or interview.\n"
        "- Use ONLY facts from the CV. Do not invent employers, tools, certificates, "
        "years, numbers or achievements.\n"
        "- Plain text. No greeting line, no sign-off, no placeholders like [Company], "
        "no markdown, no dashes used as punctuation.\n\n"
        f"CANDIDATE CV:\n{_cv_facts(master)}\n\n"
        f"ROLE: {job.get('title', '')}\nCOMPANY: {job.get('company', '')}\n"
        f"LOCATION: {job.get('location', '')}\n"
        f"LINKEDIN POST:\n{(job.get('description') or '(not available)')[:4000]}\n"
    )


def email_subject(job: dict) -> str:
    title = clean_name(job.get("title") or "", 80) or "the open role"
    return cv_builder.no_dashes(f"Application for {title}")


def compose_email(master: dict, body: str) -> str:
    """Full email text: greeting, body, sign-off with contact details."""
    contact = " | ".join(c for c in (master.get("contact") or []) if c)
    lines = ["Dear Hiring Team,", "", body.strip(), "", "Kind regards,",
             master.get("name", "")]
    if contact:
        lines.append(contact)
    return cv_builder.no_dashes("\n".join(lines).strip()).replace(", \n", "\n") + "\n"


def draft_email(webapp_url: str, token: str, to: str, subject: str, text: str,
                pdf_path: str, pdf_name: str) -> dict:
    """Ask the Apps Script to create a Gmail DRAFT (never sent)."""
    with open(pdf_path, "rb") as f:
        pdf_b64 = base64.b64encode(f.read()).decode()
    payload = {"token": token, "action": "draft", "to": to, "subject": subject, "text": text,
               "files": [{"name": pdf_name, "mimeType": "application/pdf", "data": pdf_b64}]}
    resp = requests.post(webapp_url, json=payload, timeout=180)
    try:
        data = resp.json()
    except ValueError:
        return {"ok": False, "error": f"HTTP {resp.status_code}, not JSON"}
    if isinstance(data, dict) and not data.get("ok") and "missing folder" in str(data.get("error")):
        data["error"] = "the Apps Script is the old version (update it, see apps_script/README.md)"
    return data if isinstance(data, dict) else {"ok": False, "error": "bad response"}


async def run_email(job_id: str) -> int:
    """Email button: tailored CV (reworded bullets) + Gmail draft to the post's address."""
    import linkedin_posts

    supa_url = _env("SUPABASE_URL")
    supa_key = _env("SUPABASE_SERVICE_KEY") or _env("SUPABASE_KEY")
    groq_key = _env("GROQ_API_KEY")
    webapp = _env("DRIVE_WEBAPP_URL")
    token = _env("DRIVE_UPLOAD_TOKEN")
    tg_token = _env("TELEGRAM_BOT_TOKEN")
    chat = _env("TELEGRAM_CHAT_ID")

    def reply(text: str) -> None:
        if tg_token and chat:
            tg.send_message(tg_token, chat, text)

    job = db.get_job_by_id(supa_url, supa_key, job_id)
    if not job:
        _log(f"job {job_id} not found")
        reply("\u2709\ufe0f Could not find that post in the database.")
        return 1
    label = f"{job.get('title', '')} @ {job.get('company', '')}"
    master = cv_builder.load_master(supa_url, supa_key)
    if not master:
        _log("no master CV (cv_master needs the service role key)")
        reply("\u2709\ufe0f No master CV found, so I could not build the CV.")
        return 1
    own = {c.strip().lower() for c in (master.get("contact") or []) if "@" in (c or "")}
    to = linkedin_posts.contact_email(job.get("description") or "", ignore=own)
    if not to:
        _log("no email address in the post")
        reply("\u2709\ufe0f This post shows no email address, so there is nobody to draft to. "
              "Use \U0001f4c1 CV + Cover Letter instead.")
        return 1
    if not (webapp and token):
        _log("Drive/Gmail script not connected (DRIVE_WEBAPP_URL / DRIVE_UPLOAD_TOKEN)")
        reply("\u2709\ufe0f The Google Apps Script is not connected, so I cannot create "
              "the Gmail draft (see apps_script/README.md).")
        return 1

    master = cv_builder.localize(master, job.get("location") or "")
    info = {"job_title": job.get("title", ""), "company": job.get("company", "")}
    cv, tailored = cv_builder.tailor(master, info, job.get("description") or "", groq_key,
                                     reword=True)
    _log(f"CV {'tailored (reworded bullets)' if tailored else 'not tailored (Groq unavailable), using master'}")
    body = write_letter_body(master, job, groq_key, prompt=build_email_prompt(master, job))
    _log(f"email body {'written' if body else 'not written'}")
    if not body:
        body = (f"I am writing to apply for the {job.get('title') or 'role'} position I saw in "
                "your LinkedIn post. My CV is attached, and I would welcome the chance to "
                "discuss how my experience fits the role.")
    text = compose_email(master, body)

    with tempfile.TemporaryDirectory() as tmp:
        pdf_name = cv_builder.file_name(cv, info)
        pdf_path = os.path.join(tmp, pdf_name)
        await cv_builder.render_pdf(cv, pdf_path)
        result = draft_email(webapp, token, to, email_subject(job), text, pdf_path, pdf_name)
    if result.get("ok"):
        _log("Gmail draft created")
        note = "" if tailored else "\nThe CV is your master CV (AI tailoring was unavailable)."
        reply(f"\u2709\ufe0f Gmail draft ready (not sent): {label}\nTo: {to}\n"
              f"Tailored CV attached.{note}\nReview and send it from Gmail Drafts:\n"
              + (result.get("draftUrl") or "https://mail.google.com/mail/u/0/#drafts"))
        return 0
    _log(f"draft failed: {result.get('error')}")
    reply(f"\u2709\ufe0f Could not create the Gmail draft ({result.get('error')}).")
    return 1


def compose_letter(master: dict, job: dict, body: str, today: str | None = None) -> str:
    """Full letter text for the Google Doc."""
    today = today or datetime.now(timezone.utc).strftime("%d %B %Y")
    contact = " | ".join(master.get("contact") or [])
    head = [master.get("name", ""), contact, "", today, "",
            "Hiring Manager", job.get("company") or "", "",
            f"Re: {job.get('title') or 'Application'}", "", "Dear Hiring Manager,", ""]
    tail = ["", "Sincerely,", master.get("name", "")]
    return "\n".join([h for h in head if h is not None] + [body] + tail).strip() + "\n"


def job_doc_text(job: dict) -> str:
    return "\n".join([
        f"{job.get('title', '')} - {job.get('company', '')}",
        f"Location: {job.get('location', '')}",
        f"Posted: {job.get('date_posted', '')}",
        f"Link: {job.get('url', '')}",
        "",
        job.get("description") or "(Description not stored for this job.)",
    ])


# ── Drive upload (Apps Script web app) ────────────────────────────────────────

def upload(webapp_url: str, token: str, folder: str, pdf_path: str, pdf_name: str,
           docs: list[dict]) -> dict:
    with open(pdf_path, "rb") as f:
        pdf_b64 = base64.b64encode(f.read()).decode()
    payload = {
        "token": token,
        "root": ROOT_FOLDER,
        "folder": folder,
        "files": [{"name": pdf_name, "mimeType": "application/pdf", "data": pdf_b64}],
        "docs": docs,
    }
    # Apps Script answers with a 302 to googleusercontent; requests follows it
    # with a GET, which is how the web app returns its JSON output.
    resp = requests.post(webapp_url, json=payload, timeout=180)
    try:
        data = resp.json()
    except ValueError:
        return {"ok": False, "error": f"HTTP {resp.status_code}, not JSON (check the web app URL "
                                      f"and that it is deployed for 'Anyone')"}
    return data if isinstance(data, dict) else {"ok": False, "error": "bad response"}


def check_telegram() -> int:
    """How do button presses reach us? Prints the webhook host (never the token),
    pending updates and Telegram's last delivery error."""
    from urllib.parse import urlparse
    token = _env("TELEGRAM_BOT_TOKEN")
    try:
        info = requests.get(f"https://api.telegram.org/bot{token}/getWebhookInfo",
                            timeout=20).json().get("result") or {}
    except Exception as exc:
        _log(f"getWebhookInfo failed: {type(exc).__name__}")
        return 1
    url = info.get("url") or ""
    _log(f"webhook: {'set -> ' + (urlparse(url).netloc + urlparse(url).path) if url else 'NOT set (polling mode)'}")
    _log(f"pending updates: {info.get('pending_update_count')}")
    _log(f"allowed updates: {info.get('allowed_updates') or 'default (all)'}")
    if info.get("last_error_message"):
        _log(f"last error: {info.get('last_error_message')} at {info.get('last_error_date')}")
    return 0


def send_card(job_id: str) -> int:
    """Send this job's Telegram card with the job buttons (button test)."""
    supa_key = _env("SUPABASE_SERVICE_KEY") or _env("SUPABASE_KEY")
    job = db.get_job_by_id(_env("SUPABASE_URL"), supa_key, job_id)
    if not job:
        _log(f"job {job_id} not found")
        return 1
    ok = tg.send_job_alert_with_button(_env("TELEGRAM_BOT_TOKEN"), _env("TELEGRAM_CHAT_ID"),
                                       job, job_id=job_id)
    _log("card sent" if ok else "card NOT sent")
    return 0 if ok else 1


# ── Main ───────────────────────────────────────────────────────────────────────

async def run(job_id: str) -> int:
    supa_url = _env("SUPABASE_URL")
    supa_key = _env("SUPABASE_SERVICE_KEY") or _env("SUPABASE_KEY")
    groq_key = _env("GROQ_API_KEY")
    webapp = _env("DRIVE_WEBAPP_URL")
    token = _env("DRIVE_UPLOAD_TOKEN")
    tg_token = _env("TELEGRAM_BOT_TOKEN")
    chat = _env("TELEGRAM_CHAT_ID")

    def reply(text: str) -> None:
        if tg_token and chat:
            tg.send_message(tg_token, chat, text)

    job = db.get_job_by_id(supa_url, supa_key, job_id)
    if not job:
        _log(f"job {job_id} not found")
        reply("\U0001f4c1 Could not find that job in the database.")
        return 1
    label = f"{job.get('title', '')} @ {job.get('company', '')}"

    master = cv_builder.load_master(supa_url, supa_key)
    if not master:
        _log("no master CV (cv_master needs the service role key)")
        reply("\U0001f4c1 No master CV found, so I could not build the CV.")
        return 1

    # Egypt job → Egyptian phone/address etc. (master "contact_by_country")
    master = cv_builder.localize(master, job.get("location") or "")
    info = {"job_title": job.get("title", ""), "company": job.get("company", "")}
    cv, tailored = cv_builder.tailor(master, info, job.get("description") or "", groq_key)
    _log(f"CV {'tailored' if tailored else 'not tailored (Groq unavailable), using master'}")

    body = write_letter_body(master, job, groq_key)
    _log(f"cover letter {'written' if body else 'not written'}")

    notes = []
    if not tailored:
        notes.append("CV is your master CV (AI tailoring was unavailable).")
    if not body:
        notes.append("Cover letter could not be written this time; press the button again later.")
    letter = compose_letter(master, job, body) if body else ""

    with tempfile.TemporaryDirectory() as tmp:
        pdf_name = cv_builder.file_name(cv, info)
        pdf_path = os.path.join(tmp, pdf_name)
        await cv_builder.render_pdf(cv, pdf_path)

        if webapp and token:
            company = clean_name(job.get("company") or "", 40) or "Company"
            docs = [{"name": f"Job Description - {company}", "text": job_doc_text(job)}]
            if letter:
                docs.insert(0, {"name": f"Cover Letter - {company}", "text": letter})
            result = upload(webapp, token, folder_name(job), pdf_path, pdf_name, docs)
            if result.get("ok"):
                _log("uploaded")
                reply("\U0001f4c1 Drive folder ready: " + label + "\n"
                      + ("Tailored CV (PDF) + cover letter (Google Doc) + job description\n"
                         if letter else "Tailored CV (PDF) + job description\n")
                      + "\n".join(notes) + ("\n" if notes else "")
                      + result.get("folderUrl", ""))
                return 0
            _log(f"upload failed: {result.get('error')}")
            notes.insert(0, f"Drive upload failed ({result.get('error')}), so here are the files.")
        else:
            _log("Drive not connected (DRIVE_WEBAPP_URL / DRIVE_UPLOAD_TOKEN), sending to Telegram")
            notes.insert(0, "Drive is not connected yet (see apps_script/README.md), "
                            "so here are the files.")

        # Fallback: deliver straight to the Telegram chat.
        sent = tg_token and chat and tg.send_document(
            tg_token, chat, pdf_path, filename=pdf_name,
            caption=f"\U0001f4c4 Tailored CV: {label}\n" + "\n".join(notes))
        if letter:
            reply("\U0001f4dd Cover letter: " + label + "\n\n" + letter)
    _log("sent to Telegram" if sent else "Telegram send failed")
    return 0 if sent else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    p = argparse.ArgumentParser(description="Build a Drive folder with CV + cover letter for a job")
    p.add_argument("--job-id", required=True)
    p.add_argument("--send-card", action="store_true",
                   help="only (re)send the job card with its buttons, to test the button")
    p.add_argument("--check-telegram", action="store_true",
                   help="print how button presses reach us (webhook or polling)")
    p.add_argument("--email", action="store_true",
                   help="Email button: Gmail draft with a tailored CV to the address in the post")
    args = p.parse_args()
    if args.check_telegram:
        sys.exit(check_telegram())
    if args.send_card:
        sys.exit(send_card(args.job_id.strip()))
    if args.email:
        sys.exit(asyncio.run(run_email(args.job_id.strip())))
    sys.exit(asyncio.run(run(args.job_id.strip())))
