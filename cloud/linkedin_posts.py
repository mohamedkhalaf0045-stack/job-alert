"""
LinkedIn posts: find jobs that people announce in ordinary LinkedIn posts
("We are hiring ... send your CV to ..."), not in LinkedIn job listings.

A separate feature with its own on/off switch (bot_state `setting_posts_enabled`,
"1" on / "0" off; on by default once the SERPER_API_KEY secret exists). It does
not change the job scan, the Fast Lane or the gap monitor.

How it works (linkedin_posts.yml, every 3 hours):
  1. Search Google through Serper.dev for public LinkedIn posts from the last
     24 hours: site:linkedin.com/posts + hiring words + the fast keywords
     (setting_fast_keywords) + the target countries. No LinkedIn login is used.
  2. Read each post's public page for the full text (the search snippet is used
     when LinkedIn blocks the page). The posting time comes from the post id.
  3. Keep posts that read like a hiring post, match a keyword and are in the
     UAE, Egypt or Oman. Groq (small model) names the role, company and city.
  4. Store them in `jobs` with source "LinkedIn Post" and job_id "post_<id>",
     the post text as the description, then score and alert them with the
     enricher, so they arrive in Telegram as normal job cards.
  5. Cards whose post shows an email address get an "Email" button
     (telegram_notify.job_keyboard): it drafts a Gmail email to that address
     with a tailored CV attached (drive_pack.py --email). Drafts only.

Budget: each run uses up to `setting_posts_max_queries` searches (default 6).
Every 3 hours that is about 48 a day; Serper's free 2,500 searches last about
7 weeks. Diagnostics (counts only) go to bot_state `linkedin_posts_last`.

Public repo: logs never print post text or email addresses.

Env: SERPER_API_KEY, SUPABASE_URL, SUPABASE_KEY (service role), GROQ_API_KEY,
     TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (used by the enricher)
"""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import requests

_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _DIR)

SOURCE = "LinkedIn Post"
ENABLED_KEY = "setting_posts_enabled"
MAX_QUERIES_KEY = "setting_posts_max_queries"
LAST_KEY = "linkedin_posts_last"
SERPER_URL = "https://google.serper.dev/search"
DEFAULT_MAX_QUERIES = 6
KEYWORDS_PER_QUERY = 5
MAX_AGE_HOURS = 48
TARGET_COUNTRIES = ("UAE", "Egypt", "Oman")
LOCATION_TERMS = '(UAE OR Dubai OR "Abu Dhabi" OR Sharjah OR Egypt OR Cairo OR Oman OR Muscat)'
HIRING_TERMS = '(hiring OR vacancy OR "send your CV" OR "send your resume" OR "looking for")'
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
EXTRACT_MODEL = "openai/gpt-oss-20b"   # own quota; the enricher uses the 120b model

HIRING_RE = re.compile(
    r"\b(hiring|we are looking for|we're looking for|looking for an?|vacanc(y|ies)|"
    r"job opening|open position|open role|join our team|send (your )?(cv|resume)|"
    r"share (your )?(cv|resume)|apply now|immediate joiner|urgent(ly)? (requirement|hiring))\b",
    re.I)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_JUNK_EMAIL = re.compile(
    r"(noreply|no-reply|donotreply|example\.(com|org)|linkedin\.com|sentry|"
    r"\.(png|jpe?g|gif|webp|svg)$)", re.I)


def _log(msg: str) -> None:
    print(f"[linkedin_posts] {msg}", flush=True)


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip().strip("\ufeff")


# ── Pure helpers (tested) ──────────────────────────────────────────────────────

def contact_email(text: str, ignore=()) -> str:
    """First usable email address in the post text, or ''."""
    ignore = {e.lower() for e in ignore or ()}
    for raw in EMAIL_RE.findall(text or ""):
        email = raw.strip(".").lower()
        if email in ignore or _JUNK_EMAIL.search(email):
            continue
        return email
    return ""


def activity_id(url: str) -> str:
    """LinkedIn post id from a post URL ('activity-7281...' or 'urn:li:activity:7281...')."""
    m = re.search(r"(?:activity|share|ugcPost)[-:](\d{16,20})", url or "")
    return m.group(1) if m else ""


def posted_at(post_id: str) -> datetime | None:
    """Posting time encoded in a LinkedIn post id (first 41 bits = epoch ms)."""
    try:
        ms = int(post_id) >> 22
        dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return dt if datetime(2015, 1, 1, tzinfo=timezone.utc) < dt else None


def canonical_post_url(url: str) -> str:
    url = (url or "").split("?")[0].split("#")[0].rstrip("/")
    return url.replace("://linkedin.com", "://www.linkedin.com").replace(
        "://ae.linkedin.com", "://www.linkedin.com").replace("://eg.linkedin.com", "://www.linkedin.com")


def build_queries(keywords: list[str], max_queries: int = DEFAULT_MAX_QUERIES,
                  per_query: int = KEYWORDS_PER_QUERY) -> list[str]:
    """A few broad Google queries covering the keywords in groups."""
    kws = [k.strip() for k in keywords if k and k.strip()]
    groups = [kws[i:i + per_query] for i in range(0, len(kws), per_query)]
    queries = []
    for group in groups[:max(0, max_queries)]:
        terms = " OR ".join(f'"{k}"' for k in group)
        queries.append(f"site:linkedin.com/posts {HIRING_TERMS} ({terms}) {LOCATION_TERMS}")
    return queries


def matched_keyword(text: str, keywords: list[str]) -> str:
    low = (text or "").lower()
    for k in keywords:
        if k and re.search(rf"(?<![a-z]){re.escape(k.lower())}(?![a-z])", low):
            return k
    return ""


def is_hiring_post(text: str) -> bool:
    return bool(HIRING_RE.search(text or ""))


def post_text_from_html(page: str) -> tuple[str, str]:
    """(post text, author) from a public LinkedIn post page, or ('', '')."""
    if not page:
        return "", ""
    for block in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            body = item.get("articleBody") or item.get("text") or ""
            if body:
                author = item.get("author") or {}
                if isinstance(author, list):
                    author = author[0] if author else {}
                name = author.get("name", "") if isinstance(author, dict) else ""
                return html.unescape(body).strip(), html.unescape(name).strip()
    m = re.search(r'<meta[^>]+property="og:description"[^>]+content="([^"]*)"', page)
    if m:
        return html.unescape(m.group(1)).strip(), ""
    return "", ""


def heuristic_job(text: str, keyword: str, author: str) -> dict:
    """Fallback when Groq is unavailable: keyword as the title, author as company."""
    import cv_builder

    country = cv_builder.country_of(text)
    return {"title": keyword or "Job from a LinkedIn post", "company": author or "LinkedIn post",
            "location": country}


def parse_extraction(raw: str) -> dict | None:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


# ── Network steps ─────────────────────────────────────────────────────────────

def search(query: str, api_key: str) -> list[dict]:
    """Serper.dev Google results from the last 24 hours."""
    try:
        resp = requests.post(SERPER_URL, headers={"X-API-KEY": api_key,
                                                  "Content-Type": "application/json"},
                             json={"q": query, "num": 20, "tbs": "qdr:d"}, timeout=30)
    except requests.RequestException as exc:
        _log(f"search error: {type(exc).__name__}")
        return []
    if resp.status_code != 200:
        _log(f"search HTTP {resp.status_code}")
        return []
    return resp.json().get("organic") or []


def fetch_post(url: str) -> tuple[str, str]:
    try:
        import linkedin
        page = linkedin._fetch(url, "") or ""
    except Exception:
        page = ""
    return post_text_from_html(page)


def extract_job(text: str, groq_key: str) -> dict | None:
    """{'is_job_post', 'title', 'company', 'location'} from Groq, or None."""
    if not groq_key:
        return None
    prompt = (
        "This is a LinkedIn post. Decide if it announces a job opening, and if so name it.\n"
        "Return JSON only: {\"is_job_post\": true/false, \"title\": \"job title\", "
        "\"company\": \"hiring company, or '' if not named\", "
        "\"location\": \"city, country\"}\n"
        "Use only what the post says. If several roles are listed, give the first IT role.\n\n"
        f"POST:\n{text[:3000]}"
    )
    try:
        resp = requests.post(
            GROQ_URL, headers={"Authorization": f"Bearer {groq_key}",
                               "Content-Type": "application/json"},
            json={"model": EXTRACT_MODEL, "temperature": 0, "reasoning_effort": "low",
                  "max_completion_tokens": 1024,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=45)
        if resp.status_code != 200:
            _log(f"extract HTTP {resp.status_code}")
            return None
        return parse_extraction(resp.json()["choices"][0]["message"]["content"])
    except Exception as exc:
        _log(f"extract error: {type(exc).__name__}")
        return None


def candidates(results: list[dict], keywords: list[str], now: datetime,
               max_age_h: float = MAX_AGE_HOURS, fetch=fetch_post) -> list[dict]:
    """Search results -> hiring posts in the target countries (not yet named)."""
    import cv_builder

    out, seen = [], set()
    for r in results:
        url = canonical_post_url(r.get("link") or "")
        pid = activity_id(url)
        if not pid or pid in seen:
            continue
        seen.add(pid)
        when = posted_at(pid)
        if when and now - when > timedelta(hours=max_age_h):
            continue
        text, author = fetch(url)
        text = text or f"{r.get('title', '')}\n{r.get('snippet', '')}".strip()
        if not is_hiring_post(text):
            continue
        keyword = matched_keyword(text, keywords)
        if not keyword:
            continue
        if cv_builder.country_of(text) not in TARGET_COUNTRIES:
            continue
        out.append({"id": pid, "url": url, "text": text, "author": author,
                    "keyword": keyword, "posted": when})
    return out


def to_job(post: dict, groq_key: str) -> dict | None:
    """A db.sync_jobs row for this post, or None if Groq says it is no job post."""
    import cv_builder

    info = extract_job(post["text"], groq_key)
    if info is not None and info.get("is_job_post") is False:
        return None
    base = heuristic_job(post["text"], post["keyword"], post.get("author", ""))
    info = info or {}
    title = (str(info.get("title") or "").strip() or base["title"])[:150]
    company = (str(info.get("company") or "").strip() or post.get("author") or base["company"])[:120]
    location = str(info.get("location") or "").strip() or base["location"]
    if cv_builder.country_of(location) not in TARGET_COUNTRIES:
        location = base["location"] or location
    when = post.get("posted")
    return {"Id": f"post_{post['id']}", "Title": title, "Company": company,
            "Location": location, "Url": post["url"],
            "PostedDate": when.strftime("%Y-%m-%dT%H:%M:%SZ") if when else "",
            "_text": post["text"]}


# ── Main ───────────────────────────────────────────────────────────────────────

def _score_and_alert(job_ids: list[str]) -> None:
    cmd = [sys.executable, os.path.join(_DIR, "enricher.py"), "--job-ids", ",".join(job_ids),
           "--alert", "--prefer-cloud"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=900)
        for line in (proc.stdout or "").splitlines():
            if any(s in line for s in ("Score:", "Telegram", "Done.", "quota exhausted")):
                _log("  enricher: " + line.strip())
        if proc.returncode != 0:
            _log(f"enricher exited {proc.returncode}")
    except subprocess.TimeoutExpired:
        _log("enricher timed out")


def run() -> int:
    import db

    supa_url = _env("SUPABASE_URL")
    supa_key = _env("SUPABASE_SERVICE_KEY") or _env("SUPABASE_KEY")
    serper = _env("SERPER_API_KEY")
    groq_key = _env("GROQ_API_KEY")
    if not supa_url or not supa_key:
        _log("SUPABASE_URL / SUPABASE_KEY missing")
        return 1
    if (db.get_config(supa_url, supa_key, ENABLED_KEY, "1") or "1").strip() in ("0", "false", "off"):
        _log(f"off ({ENABLED_KEY} = 0)")
        return 0
    if not serper:
        _log("SERPER_API_KEY is not set, nothing to do (see docs/MEMORY.md, LinkedIn posts)")
        return 0
    try:
        max_q = int(db.get_config(supa_url, supa_key, MAX_QUERIES_KEY, str(DEFAULT_MAX_QUERIES)))
    except (TypeError, ValueError):
        max_q = DEFAULT_MAX_QUERIES
    raw = db.get_config(supa_url, supa_key, "setting_fast_keywords", "") or ""
    keywords = [k.strip() for k in raw.split(",") if k.strip()]
    if not keywords:
        import fastlane
        keywords = list(fastlane.DEFAULT_KEYWORDS)

    now = datetime.now(timezone.utc)
    results = []
    queries = build_queries(keywords, max_q)
    for q in queries:
        results += search(q, serper)
    posts = candidates(results, keywords, now)
    jobs = [j for j in (to_job(p, groq_key) for p in posts) if j]
    _log(f"{len(queries)} searches, {len(results)} results, {len(posts)} hiring posts, "
         f"{len(jobs)} job posts")

    new_ids = []
    if jobs:
        summary = db.sync_jobs(supa_url, supa_key, jobs, source=SOURCE)
        sb = db._get_client(supa_url, supa_key)
        for job in summary.get("new_jobs") or []:
            try:   # the post text is the description (scoring + Email button)
                sb.table("jobs").update({"description": job["_text"][:6000]}).eq(
                    "job_id", job["Id"]).execute()
                new_ids.append(job["Id"])
            except Exception as exc:
                _log(f"description update failed: {type(exc).__name__}")
        _log(f"{summary.get('inserted', 0)} new, {summary.get('seen', 0) + summary.get('updated', 0)} known")
    if new_ids:
        _score_and_alert(new_ids)
    try:
        db.set_config(supa_url, supa_key, LAST_KEY, json.dumps({
            "at": now.isoformat(), "searches": len(queries), "results": len(results),
            "hiring_posts": len(posts), "job_posts": len(jobs), "new": len(new_ids),
            "with_email": sum(1 for j in jobs if contact_email(j["_text"]))}))
    except Exception:
        pass
    return 0


TEST_JOB_ID = "post_0000000000000000000"   # never in the database


def test_card() -> tuple[str, dict]:
    """(text, keyboard) of a sample post card, clearly marked as a test."""
    import telegram_notify as tg

    job = {"title": "IT Support Engineer", "company": "Example Company", "location": "Dubai, UAE",
           "url": "https://www.linkedin.com/posts/example",
           "description": "We are hiring an IT Support Engineer in Dubai. "
                          "Send your CV to careers@examplecompany.test"}
    breakdown = {"overall_score": 8, "skills_match": 8, "experience_match": 8,
                 "location_match": 10, "seniority_match": 7,
                 "matched_skills": ["Microsoft 365", "Active Directory"],
                 "missing_skills": ["CCNA"],
                 "reasoning": "Sample card to show the LinkedIn posts layout."}
    text = ("\U0001f9ea TEST CARD, not a real job. This shows how LinkedIn post jobs will look. "
            "Pressing Email here creates nothing.\n\n" + tg.format_score_alert(job, breakdown))
    return text, tg.job_keyboard(TEST_JOB_ID, email=tg._post_has_email(job, TEST_JOB_ID))


def send_test_card() -> int:
    import telegram_notify as tg

    text, markup = test_card()
    ok = tg.send_message(_env("TELEGRAM_BOT_TOKEN"), _env("TELEGRAM_CHAT_ID"), text,
                         reply_markup=markup)
    _log("test card sent" if ok else "test card NOT sent")
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if "--test-card" in sys.argv:
        sys.exit(send_test_card())
    sys.exit(run())
