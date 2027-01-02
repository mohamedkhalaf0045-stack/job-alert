"""
Improver: a daily scout that looks for FREE ways to find jobs faster and
deeper (UAE, the Middle East and Europe) and sends the owner a short list to
approve in Telegram. Nothing is added to the project without approval.

Owner request (2027-01-02): keep finding free tools, GitHub repos and
features that find jobs earlier than anyone else; free tiers only; low AI
token use; check each idea can really be added; shortlist in Telegram.

No AI tokens are used. Everything is plain HTTP:
  1. Sources: every entry in cloud/improver_catalog.json (free job APIs,
     public job pages, company career-site APIs) is tested with one live
     call. The test counts how many jobs it returns and how many look like
     IT jobs, so "can it be added?" is answered by the source itself.
  2. Repos: GitHub's free search API lists job scraper / job API repos that
     were updated in the last 6 months, ranked by stars, recent activity,
     a usable licence and the regions/sites they mention.
  3. Anything the project already uses, or that was shown before, is left
     out. Up to 5 ideas go to Telegram with Approve / Skip buttons.
  4. Approve: the next run opens a GitHub issue (label `improver`) with the
     idea and how to add it, for a build session. Skip: never shown again.
     Button presses are read by the Fast Lane (button_presses.py).
  The daily message also shows how many jobs each current source found in
  the last 24 hours, so weak sources stand out.

Switch: bot_state `setting_improver_enabled` ("0" = off). State (ideas and
decisions) in bot_state `improver_ideas`.

Env: SUPABASE_URL, SUPABASE_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
     GITHUB_TOKEN (search + issues), GITHUB_REPOSITORY
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import requests

_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _DIR)

CATALOG = os.path.join(_DIR, "improver_catalog.json")
STATE_KEY = "improver_ideas"
ENABLED_KEY = "setting_improver_enabled"
MAX_IDEAS = 5
MAX_PER_KIND = 3
RESHOW_DAYS = 14          # an unanswered idea may come back after this
STATE_MAX = 500
PREFIX_OK, PREFIX_NO = "impok_", "impno_"
UA = {"User-Agent": "Mozilla/5.0 (compatible; job-alert-improver/1.0)"}
IT_RE = re.compile(r"\b(it support|help ?desk|service desk|system(s)? (admin|engineer)|sysadmin|"
                   r"network|devops|cloud|security|infrastructure|technical support|"
                   r"desktop support|it (specialist|engineer|officer|administrator))\b", re.I)
REGION_RE = re.compile(r"\b(uae|dubai|abu dhabi|gulf|gcc|middle east|mena|emea|saudi|qatar|"
                       r"egypt|europe|eu|germany|uk|remote)\b", re.I)
SITE_RE = re.compile(r"\b(linkedin|indeed|glassdoor|google jobs|bayt|naukri|gulftalent|"
                     r"greenhouse|lever|workday|ashby|wellfound|ziprecruiter)\b", re.I)
GOOD_LICENSES = {"mit", "apache-2.0", "bsd-2-clause", "bsd-3-clause", "isc", "unlicense", "mpl-2.0"}


def _log(msg: str) -> None:
    print(f"[improver] {msg}", flush=True)


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip().strip("\ufeff")


def key_of(idea_id: str) -> str:
    """Short stable key for Telegram callback data."""
    return hashlib.sha1(idea_id.encode()).hexdigest()[:10]


def load_catalog(path: str = CATALOG) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ── Source probes ──────────────────────────────────────────────────────────────

def longest_list(data) -> list:
    """The longest list anywhere in a JSON document (the job list)."""
    best: list = []
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            if len(node) > len(best):
                best = node
            stack.extend(node)
        elif isinstance(node, dict):
            stack.extend(node.values())
    return best


def _title_text(item) -> str:
    """The job's title fields only (descriptions mention 'security' or 'cloud'
    in boilerplate, which would count every job as IT)."""
    if isinstance(item, dict):
        titles = [str(v) for k, v in item.items()
                  if isinstance(v, str) and re.search(r"title|position|^name$|^text$|role", k, re.I)]
        if titles:
            return " ".join(titles)
    return json.dumps(item, ensure_ascii=False)[:300]


def measure(body: str, count: str) -> tuple[int, int]:
    """(jobs found, IT-looking jobs) from a probe response."""
    if count == "list":
        try:
            items = longest_list(json.loads(body))
        except ValueError:
            return 0, 0
        return len(items), sum(1 for i in items if IT_RE.search(_title_text(i)))
    hits = body.count(count)
    return hits, len(IT_RE.findall(body))


def probe(source: dict, get=None) -> dict:
    """One live test call. status: works / empty / blocked / error / untested."""
    spec = source.get("probe")
    if not spec:
        return {"status": "untested", "jobs": 0, "it_jobs": 0}
    get = get or requests.get
    try:
        resp = get(spec["url"], headers={**UA, **(spec.get("headers") or {})}, timeout=25)
    except requests.RequestException as exc:
        return {"status": "error", "jobs": 0, "it_jobs": 0, "note": type(exc).__name__}
    if resp.status_code in (401, 403, 429):
        return {"status": "blocked", "jobs": 0, "it_jobs": 0, "note": f"HTTP {resp.status_code}"}
    if resp.status_code != 200:
        return {"status": "error", "jobs": 0, "it_jobs": 0, "note": f"HTTP {resp.status_code}"}
    jobs, it_jobs = measure(resp.text, spec.get("count", "list"))
    return {"status": "works" if jobs else "empty", "jobs": jobs, "it_jobs": it_jobs}


def source_score(source: dict, result: dict) -> float:
    """Higher = more worth proposing. Working free sources with IT jobs first."""
    kind = source.get("kind")
    if kind in ("idea", "key"):
        base = 3.0 if kind == "idea" else 2.0      # not testable here, still useful
        if re.search(r"uae|gulf|middle east|egypt", source.get("region", ""), re.I):
            base += 1.5
        return base
    if result["status"] != "works":
        return 0.0
    score = 4.0 + min(result["it_jobs"], 50) / 10 + min(result["jobs"], 200) / 100
    if re.search(r"uae|gulf|middle east|egypt", source.get("region", ""), re.I):
        score += 2.0
    if "company" in source.get("name", "").lower():
        score += 1.0          # career-site APIs list jobs before LinkedIn does
    return round(score, 2)


# ── GitHub repos ───────────────────────────────────────────────────────────────

def search_repos(queries: list[str], token: str, now: datetime, get=None) -> list[dict]:
    get = get or requests.get
    since = (now - timedelta(days=180)).strftime("%Y-%m-%d")
    headers = {**UA, "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    seen, repos = set(), []
    for q in queries:
        try:
            resp = get("https://api.github.com/search/repositories",
                       params={"q": f"{q} pushed:>{since} archived:false", "sort": "stars",
                               "order": "desc", "per_page": 15}, headers=headers, timeout=25)
        except requests.RequestException:
            continue
        if resp.status_code != 200:
            _log(f"repo search HTTP {resp.status_code}")
            continue
        for r in resp.json().get("items") or []:
            if r.get("full_name") and r["full_name"] not in seen:
                seen.add(r["full_name"])
                repos.append(r)
    return repos


def repo_score(repo: dict, already: list[str], now: datetime) -> float:
    """0 if not usable (already have it, no/closed licence, stale), else a rank."""
    name = (repo.get("full_name") or "").lower()
    text = f"{name} {repo.get('description') or ''} {' '.join(repo.get('topics') or [])}"
    if any(re.search(rf"(?<![a-z]){re.escape(a)}(?![a-z])", name) for a in already) and \
            not SITE_RE.search(repo.get("description") or ""):
        return 0.0
    lic = ((repo.get("license") or {}).get("spdx_id") or "").lower()
    if lic not in GOOD_LICENSES:
        return 0.0               # GPL/none: cannot reuse the code in this project freely
    try:
        pushed = datetime.fromisoformat(repo["pushed_at"].replace("Z", "+00:00"))
    except (KeyError, ValueError, AttributeError):
        return 0.0
    age_days = (now - pushed).days
    if age_days > 180:
        return 0.0
    score = math.log10(max(repo.get("stargazers_count") or 0, 1) + 1) * 2
    score += 1.5 if age_days <= 30 else 0.5
    score += 1.0 if (repo.get("language") or "") == "Python" else 0.0
    score += min(len(set(m.lower() for m in SITE_RE.findall(text))), 4) * 0.5
    score += 1.5 if REGION_RE.search(text) and re.search(r"uae|gulf|middle east|mena|dubai|saudi|egypt",
                                                          text, re.I) else 0.0
    return round(score, 2)


# ── Shortlist ─────────────────────────────────────────────────────────────────

def build_ideas(catalog: dict, probes: dict, repos: list[dict], now: datetime) -> list[dict]:
    ideas = []
    for s in catalog.get("sources") or []:
        r = probes.get(s["id"]) or {"status": "untested", "jobs": 0, "it_jobs": 0}
        score = source_score(s, r)
        if score <= 0:
            continue
        if s["kind"] in ("api", "page"):
            check = f"tested today: {r['jobs']} jobs, {r['it_jobs']} IT"
        elif s["kind"] == "key":
            check = "needs a free key, not tested"
        else:
            check = "technique, needs a target list"
        ideas.append({"id": f"source:{s['id']}", "kind": "source", "name": s["name"],
                      "region": s.get("region", ""), "cost": s.get("cost", ""),
                      "url": s.get("url", ""), "how": s.get("how", ""), "check": check,
                      "score": score})
    already = catalog.get("already_have") or []
    for r in repos:
        score = repo_score(r, already, now)
        if score <= 0:
            continue
        lic = ((r.get("license") or {}).get("spdx_id") or "")
        ideas.append({"id": f"repo:{r['full_name']}", "kind": "repo", "name": r["full_name"],
                      "region": "", "cost": f"free, {lic} licence",
                      "url": r.get("html_url", ""), "how": (r.get("description") or "")[:160],
                      "check": f"{r.get('stargazers_count', 0)} stars, {r.get('language') or '?'}, "
                               f"updated {r.get('pushed_at', '')[:10]}",
                      "score": score})
    return sorted(ideas, key=lambda i: -i["score"])


def pick(ideas: list[dict], state: dict, now: datetime,
         limit: int = MAX_IDEAS, per_kind: int = MAX_PER_KIND) -> list[dict]:
    """New ideas only: never a decided one, and an unanswered one after RESHOW_DAYS."""
    chosen, kinds = [], {}
    for idea in ideas:
        prev = state.get(key_of(idea["id"]))
        if prev:
            if prev.get("status") in ("approved", "skipped", "built"):
                continue
            try:
                shown = datetime.fromisoformat(prev.get("shown_at", ""))
            except ValueError:
                shown = now
            if now - shown < timedelta(days=RESHOW_DAYS):
                continue
        if kinds.get(idea["kind"], 0) >= per_kind:
            continue
        kinds[idea["kind"]] = kinds.get(idea["kind"], 0) + 1
        chosen.append(idea)
        if len(chosen) >= limit:
            break
    return chosen


def format_message(chosen: list[dict], health: dict[str, int], approved_waiting: int = 0) -> tuple[str, dict | None]:
    lines = ["\U0001f9ed Improver: free ways to find jobs faster (approve to build)", ""]
    for n, idea in enumerate(chosen, 1):
        lines += [f"{n}. {idea['name']} ({'repo' if idea['kind'] == 'repo' else 'source'})",
                  f"   {idea['region'] + ', ' if idea['region'] else ''}{idea['cost']}",
                  f"   Check: {idea['check']}",
                  f"   How: {idea['how']}" if idea["how"] else "",
                  f"   {idea['url']}", ""]
    if not chosen:
        lines += ["No new ideas today.", ""]
    if health:
        top = ", ".join(f"{src} {n}" for src, n in sorted(health.items(), key=lambda kv: -kv[1]))
        lines.append(f"Jobs found in the last 24h by source: {top}")
    if approved_waiting:
        lines.append(f"Approved and waiting to be built: {approved_waiting} (GitHub issues labelled improver)")
    text = "\n".join(l for l in lines if l is not None).replace("\u2014", ",").replace("\u2013", ",")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    rows = [[{"text": f"\u2705 {n}", "callback_data": PREFIX_OK + key_of(i["id"])},
             {"text": f"\u274c {n}", "callback_data": PREFIX_NO + key_of(i["id"])}]
            for n, i in enumerate(chosen, 1)]
    return text, ({"inline_keyboard": rows} if rows else None)


def remember(state: dict, chosen: list[dict], now: datetime) -> dict:
    for idea in chosen:
        k = key_of(idea["id"])
        prev = state.get(k) or {}
        state[k] = {**{f: idea[f] for f in ("id", "kind", "name", "url", "how", "region", "cost", "check")},
                    "status": "shown", "shown_at": now.isoformat(), "issue": prev.get("issue")}
    if len(state) > STATE_MAX:   # drop the oldest undecided ideas first
        order = sorted(state, key=lambda k: (state[k].get("status") != "shown", state[k].get("shown_at", "")))
        for k in order[:len(state) - STATE_MAX]:
            state.pop(k, None)
    return state


def decide(state: dict, data: str) -> tuple[str, bool]:
    """Apply an Approve/Skip press. Returns (reply text, state changed)."""
    if data.startswith(PREFIX_OK):
        key, status = data[len(PREFIX_OK):], "approved"
    elif data.startswith(PREFIX_NO):
        key, status = data[len(PREFIX_NO):], "skipped"
    else:
        return "", False
    idea = state.get(key)
    if not idea:
        return "That idea is no longer in the list.", False
    if idea.get("status") == status:
        return "", False
    idea["status"] = status
    idea["decided_at"] = datetime.now(timezone.utc).isoformat()
    if status == "approved":
        return (f"\u2705 Approved: {idea['name']}. It becomes a GitHub issue for the next build "
                "session; nothing changes in Job Alert until it is built."), True
    return f"\u274c Skipped: {idea['name']}. It will not be suggested again.", True


# ── Storage, Telegram, GitHub ─────────────────────────────────────────────────

def load_state(url: str, key: str) -> dict:
    import db
    try:
        data = json.loads(db.get_config(url, key, STATE_KEY, "{}") or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(url: str, key: str, state: dict) -> None:
    import db
    db.set_config(url, key, STATE_KEY, json.dumps(state, ensure_ascii=False))


def handle_press(url: str, key: str, tg_token: str, cb: dict) -> bool:
    """Called by button_presses for impok_/impno_ presses."""
    import telegram_notify as tg
    state = load_state(url, key)
    reply, changed = decide(state, cb["data"])
    if changed:
        save_state(url, key, state)
    tg.answer_callback_query(tg_token, cb["callback_query_id"], text=(reply or "Already noted")[:180])
    if reply:
        tg.send_message(tg_token, cb["chat_id"], reply)
    return changed


def source_health(url: str, key: str, now: datetime) -> dict[str, int]:
    import db
    try:
        sb = db._get_client(url, key)
        rows = (sb.table("jobs").select("source")
                .gte("date_collected", (now - timedelta(hours=24)).isoformat())
                .limit(5000).execute().data) or []
    except Exception:
        return {}
    counts: dict[str, int] = {}
    for r in rows:
        src = r.get("source") or "?"
        counts[src] = counts.get(src, 0) + 1
    return counts


def issue_body(idea: dict) -> str:
    return "\n".join([
        f"Approved by the owner in Telegram from the daily Improver shortlist.",
        "",
        f"- **Idea:** {idea['name']} ({idea['kind']})",
        f"- **Region:** {idea.get('region') or 'n/a'}",
        f"- **Cost:** {idea.get('cost') or 'free'}",
        f"- **Check:** {idea.get('check') or ''}",
        f"- **Link:** {idea.get('url') or ''}",
        f"- **How to add:** {idea.get('how') or ''}",
        "",
        "Build it as a separate, switchable source that does not change the current scans "
        "(no em dashes in output, no hyphens in new filenames), with tests, then close this issue.",
        "",
        "---",
        "_Generated by [Claude Code](https://claude.ai/code)_",
    ])


def open_issues(state: dict, gh_token: str, repo: str, post=None) -> int:
    """GitHub issue for each approved idea that has none yet."""
    post = post or requests.post
    opened = 0
    for idea in state.values():
        if idea.get("status") != "approved" or idea.get("issue") or not gh_token:
            continue
        try:
            resp = post(f"https://api.github.com/repos/{repo}/issues",
                        headers={"Authorization": f"Bearer {gh_token}",
                                 "Accept": "application/vnd.github+json"},
                        json={"title": f"Improver: add {idea['name']}", "body": issue_body(idea),
                              "labels": ["improver"]}, timeout=25)
        except requests.RequestException:
            continue
        if resp.status_code == 201:
            idea["issue"] = resp.json().get("number")
            opened += 1
        else:
            _log(f"issue HTTP {resp.status_code}")
    return opened


def run(dry_run: bool = False) -> int:
    import db
    import telegram_notify as tg

    url, key = _env("SUPABASE_URL"), _env("SUPABASE_KEY")
    if not url or not key:
        _log("SUPABASE_URL / SUPABASE_KEY missing")
        return 1
    if (db.get_config(url, key, ENABLED_KEY, "1") or "1").strip() in ("0", "false", "off"):
        _log(f"off ({ENABLED_KEY} = 0)")
        return 0
    now = datetime.now(timezone.utc)
    catalog = load_catalog()
    probes = {s["id"]: probe(s) for s in catalog["sources"]}
    for sid, r in probes.items():
        _log(f"source {sid}: {r['status']} {r['jobs']} jobs, {r['it_jobs']} IT {r.get('note', '')}".rstrip())
    repos = search_repos(catalog.get("repo_queries") or [], _env("GITHUB_TOKEN"), now)
    ideas = build_ideas(catalog, probes, repos, now)
    state = load_state(url, key)
    chosen = pick(ideas, state, now)
    _log(f"{len(repos)} repos, {len(ideas)} usable ideas, {len(chosen)} new for today")
    for i in chosen:
        _log(f"  pick {i['id']} score {i['score']}")
    opened = 0 if dry_run else open_issues(state, _env("GITHUB_TOKEN"),
                                           _env("GITHUB_REPOSITORY") or "mohamedkhalaf0045-stack/job-alert")
    waiting = sum(1 for v in state.values() if v.get("status") == "approved")
    text, markup = format_message(chosen, source_health(url, key, now), waiting)
    if dry_run:
        _log("dry run, message not sent:\n" + text)
        return 0
    ok = True
    if chosen or opened:
        ok = tg.send_message(_env("TELEGRAM_BOT_TOKEN"), _env("TELEGRAM_CHAT_ID"), text,
                             reply_markup=markup)
        _log("shortlist sent" if ok else "shortlist NOT sent")
    # save issue numbers either way; remember the picks only if they were sent
    save_state(url, key, remember(state, chosen, now) if ok else state)
    _log(f"{opened} GitHub issue(s) opened for approved ideas")
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    p = argparse.ArgumentParser(description="Daily scout for free job sources and tools")
    p.add_argument("--dry-run", action="store_true", help="log the shortlist, send nothing, save nothing")
    sys.exit(run(dry_run=p.parse_args().dry_run))
