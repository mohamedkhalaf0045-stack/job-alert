# Project Memory

Long-lived memory for Claude sessions working on job-alert (cloud sessions, the
owner's PC, and routines). Loaded automatically via `CLAUDE.md`.

**Keep it current:** at the end of any session that changes behaviour, settings,
infrastructure or decisions, update the relevant section here and commit it with
the work. Prune stale lines instead of only appending. This repo is **public**:
never write secrets, tokens, chat IDs, emails or personal data here.

Last updated: 2027-01-02

## Owner rules and preferences
- **1-hour rule:** any LinkedIn job detected more than 1h after posting is a bug
  to diagnose and fix (gap monitor + gap-fixer routine below).
- Owner wants problems fixed automatically, not just reported. Gap-fixer may push
  to main and comment on/close `gap-monitor` issues (owner approved 2026-10-10).
- Do not add manager-level keywords (owner declined "IT Manager").
- Work so far is committed straight to `main` (no PRs). For the planned big
  cleanup, ask whether to use PRs per stage.
- Owner chose to wait out Groq free-tier daily limits rather than upgrade.
- Owner communicates briefly and in mixed English; confirm intent when a request
  is ambiguous (e.g. "employee agent" meant the gap monitoring agent).

## How the system runs (current)
| Piece | Where | Notes |
|---|---|---|
| Fast Lane (cloud) | `.github/workflows/fastlane-cloud.yml` → `cloud/fastlane.py --cloud --loop 90 --duration 20700` | **Real-time path.** ~5h45m per run; on a clean finish each run dispatches the next (`Start next run` step), hourly cron is only a fallback (concurrency group queues them). Each run starts the main scan if the newest one is >6h old and none is queued/running (`Start main scan if stale` step, owner approved `fix scan` 2026-12-18), and repeats that check hourly in the background while it runs (`.github/scripts/start-main-scan-if-stale.sh`, since 2026-12-24). Polls LinkedIn every 90s, last ~60 min (`WINDOW_SECONDS`), `setting_fast_keywords` × `setting_fast_locations`; scores new jobs with Groq; Telegram alert. Heartbeat in `bot_state.fastlane_cloud_heartbeat`, catch-up state in `fastlane_cloud_last_ok`. |
| Job Alert Scan | `job-alert.yml` → `cloud/worker.py` | Full scan of all keywords × locations (~20 min, timeout 25). Cron `*/5` but GitHub only runs it every ~4–7h. Newest-first (`setting_li_sort_recent`). |
| Job Enricher | `enricher.yml` → `cloud/enricher.py --prefer-cloud` | Groq scoring (`openai/gpt-oss-120b`). |
| user-alerts / Daily Digest / health-check / cleanup | workflows of same name | Per-user alerts need service key (GitHub only). |
| Gap Monitor | `gap-monitor.yml` → `cloud/gap_monitor.py --auto-fix` | Every 3h at :15 UTC. Flags LinkedIn jobs with 1h < lag ≤ 72h once (`bot_state.gap_monitor_handled`, up to 3000 ids; current findings always kept), auto-adds safe keywords, writes `gap_monitor_last` + `linkedin_health`, opens/updates GitHub issue labeled `gap-monitor` (#9 closed 2026-10-11 after 3 clean runs; a new one opens if gaps return). |
| Gap-fixer routine | Claude routine `Gap monitor: find cause and fix late jobs`, every 3h at :20 UTC, posts into the persistent "Gap fixer (job-alert)" session (repo attached) | Reads the issue, finds root cause, fixes, comments/closes. Its prompt can only be edited from that session. Old routine "[OLD - no repo access]" is disabled. |
| Local Windows worker | `linkedin-job-worker.ps1` on owner's PC | Runs worker/enricher/user_alerts; uses local Ollama. Only while PC is on. |
| Local fast lane | `cloud/fastlane.py --loop 90` via `Start-FastLane-Hidden.vbs` startup shortcut | Ollama scoring; widens look-back after downtime. |
| Web app | `web/` (Next.js on Vercel) | Chat routes have Groq 429 retry. |
| Supabase | project `xsuqhjmonzcguedekqjt` | Settings live in `bot_state` (public-readable). |

## Key settings (bot_state)
- `setting_keywords`: 47 scan keywords as of 2026-12-20 (incl. IT Engineer, IT Officer, IT Executive,
  IT Service Delivery, System Engineer, Cloud Security Engineer added 2026-10-08; the rest mostly
  auto-added by the gap monitor). Broken `and Process Coordinator` removed 2026-12-20.
- `setting_fast_keywords`: 26 keywords (17 set 2026-10-10; `Information Security` added 2026-10-14;
  `Cloud Engineer` + `Cyber Security` added 2026-10-26; `Accounts Payable`, `Accounts Receivable`,
  `Solutions Architect`, `Financial Reporting` added 2026-12-20; `IT Specialist` + `Security Analyst`
  added 2026-12-25; all at the owner's request).
- `setting_fast_locations`: not set, so the code default applies: UAE, Egypt, Oman
  (Oman added 2026-10-12 to match `setting_location`; 26 x 3 = 78 queries/cycle).
- `setting_llm_min_score` = 5 (owner was asked about raising to 6; unanswered).
- `setting_alert_max_age_hours` = 24 (default).
- `setting_posts_enabled` (default on) / `setting_posts_max_queries` (default 6): LinkedIn posts feature.
- `setting_improver_enabled` (default on): daily Improver shortlist.

## Known issues / open items
- **Proxy:** code reads `LINKEDIN_PROXY` (repo secret or variable; any common
  format). As of 2026-10-10 the owner's secret is NOT reaching Actions
  (`linkedin_health.proxy_info.env_len = 0`). Must be added under
  Settings → Secrets and variables → Actions → Repository secrets. Webshare
  residential recommended. Since ~2026-12-28 LinkedIn 429s most GitHub-IP searches (main scan
  20-28 of 212 searches with results vs ~85 mid-Dec; Fast Lane ~70 of 78 per cycle), so the proxy
  is now the main fix for late jobs.
  Since 2026-10-26 the cloud fast lane does NOT get the proxy (owner choice, cost:
  ~58k requests/day ≈ 30-40 GB/month); main scan, enricher and gap monitor still do.
- `LINKEDIN_COOKIE` secret starts with a BOM (U+FEFF); code strips it now. Always
  `.strip().strip("﻿")` env values used in HTTP headers.
- **Security audit 2026-11-22:**
  - A fine-grained GitHub PAT was compiled into every APK (`--dart-define=GITHUB_TOKEN`) and
    the APKs are on the public Releases page → token public. Owner must REVOKE it and
    issue a new `GH_PAT` (repo secret + Vercel). Fixed in code: build-apk.yml no longer
    passes it; the app controls workflows via `web/src/app/api/mobile/github` (admin-only,
    workflow allowlist, GH_PAT server-side). Never put secrets in `--dart-define`.
  - Phase 1 APPLIED 2026-11-23 (owner said "apply it"):
    `cloud/migrations/2026-11-22-security-phase1.sql`. apply_req_* and cv_data:* are hidden
    from anon and non-admin users; update_* is admin-only to write; trigger functions are
    no longer callable via /rpc. Owner's user id is in `app_admins` (set in the DB, not
    the repo). Verified as anon: 0 private rows visible, update_apk_url not writable,
    setting_* still writable (PC worker unaffected). `jobs` still allows anon read/write.
  - Phase 2 (needs owner): PC `settings.json` SupabaseKey → service_role, then remove all
    anon writes (bot_state and jobs). The old 2026-06-10 lockdown migration is superseded.
  - Telegram webhook checks `TELEGRAM_WEBHOOK_SECRET` when set (owner: set it in Vercel and
    re-run setWebhook with secret_token). LinkedIn fetch-url SSRF fixed.
  - Still open: leaked-password protection off; restrict Firebase API key.
- Local `settings.json` holds the anon key → local runs can't read profiles (RLS).
- 2 SQL migrations were unapplied as of early Oct (check `cloud/migrations/`).
- Google OAuth for the web app still needs Supabase dashboard config.
- Unverified on PC: "multiple PowerShell windows popping up" report; first local
  pipeline run after the 2026-10-07 stdin-freeze fix.

## Data note: date_collected / source (fixed 2026-12-29)
- Until 2026-12-29 `db.sync_jobs` overwrote `source` and `date_collected` whenever a known job was
  seen again from another source (LinkedIn alert email <-> scan). On-time jobs then looked 20-36h
  late: 36 of 56 `Gmail/LinkedIn` jobs in the week before had been alerted before their recorded
  collection. Many earlier "email-only late listing" verdicts (#18 onwards) were this artifact.
  Now the first-seen `date_collected` and `source` are kept, and the gap monitor uses
  `detected_at` = the earlier of `date_collected` and `telegram_sent_at`. The PC worker keeps the
  old behaviour until its checkout is updated.

## Job quality filters
- Enricher skips (score 0, no alert) jobs LinkedIn marks "No longer accepting
  applications" (`linkedin.fetch_job_details`) and mass-posted fake listings
  (`relevance_engine.is_template_scam`: description starts "Role Description" +
  "part-time ... remote/hybrid" / "work-from-home flexibility"). Added 2026-10-11:
  ~11% of alerts over 14 days were this template (44 different fake "companies"),
  which LinkedIn removes within hours → owner saw them as expired links. Not a block.

## Easy Apply (auto-apply)
- Mobile "Easy Apply" → `apply_req_{job_id}` in bot_state → `easy-apply.yml` →
  `cloud/apply_executor.py` (Playwright + `LINKEDIN_COOKIE`). LinkedIn Easy Apply only.
- Since 2026-11-22 (owner asked for AIApply-style auto-apply): the executor reads every
  question on each form page and answers it via `cloud/apply_answers.py`: saved answers
  for that exact question → rules over the answer bank → Groq (`GROQ_API_KEY`, only when
  confident, choice answers must be a listed option). A required question with no answer
  stops the run before submitting (`status: needs_input`, list in `missing`); the app shows
  those questions, saves the answers (phone-local "Saved Answers", SharedPreferences) and
  retries. Never guesses or submits invented data.
- The job is marked `applied` only by the executor after a successful submit.
- The workflow previously installed only requests+playwright (no `supabase`), so it could
  never run; it now installs `cloud/requirements.txt`. Both earlier runs (May 2026) failed.
- Tested against a mock form only (sandbox cannot reach LinkedIn); the LinkedIn selectors
  are unverified until a real run. Tests: `python -m pytest cloud/tests`.
- Tailored CV (2026-11-22, owner's design from their uploaded resume): master CV JSON in
  the private `cv_master` table (id `default`; RLS on, no policies → service_role only;
  migration `2026-11-22-cv-master.sql`). Never put CV data in the repo or bot_state.
  `cloud/cv_builder.py`: Groq only reorders skills/bullets/certs by index and may rewrite
  headline + summary (rejected if it adds any number not in the master); renders A4 PDF
  via Playwright; executor uploads it on the resume step (`use_tailored_cv`, default on).
  Workflow needs `SUPABASE_SERVICE_ROLE_KEY` (passed as SUPABASE_SERVICE_KEY); input
  `cv_only` builds the PDF without applying; PDF kept 7 days as an artifact. Public repo:
  logs show question + source only, never answer values. To change the CV, update the
  `cv_master` row (no app editor yet).
- Country contact switch (owner, 2026-12-20): optional `contact_by_country` in the private
  master CV, e.g. `{"Egypt": {"contact": [...], "contact_extra": "", "phone", "city"}}`.
  A job whose location is in that country (`cv_builder.country_of`, aliases incl. Cairo/Giza/
  Alexandria) gets those details on the tailored CV and cover letter (drive_pack, executor) and
  as the Easy Apply phone/city answers. Values live only in `cv_master`, never in the repo.
- Ideas not built yet: apply queue with daily limit, Greenhouse/Lever company forms,
  editing the master CV from the app.

## Drive pack (CV + cover letter → Google Drive)
- Every Telegram job card (worker, enricher/Fast Lane score alerts, score updates) has ONE
  creation button, **📁 CV + Cover Letter** (`drive_<job_id>`; shared `telegram_notify.job_keyboard`),
  plus Analyze (worker cards) and 👍/👎. Since 2026-12-29 the per-user instant cards from `user_alerts.py`
  ("📋 [score/10] ...") get the same buttons, but only in the owner's chat (`TELEGRAM_CHAT_ID`). Owner rule (2026-12-29, replaces the 2026-12-20 "only when pressed"): jobs scored
  **6/10 or higher get the pack automatically**; 5 or lower only when the button is pressed.
  `cloud/auto_drive.py` runs every Fast Lane cycle: new jobs with `llm_score` >= bot_state
  `setting_drive_auto_min_score` (default 6; 0 = off), collected after `drive_auto_since` (set on the
  first sweep, no backfill), posting within `setting_alert_max_age_hours`, max 3 per cycle; started
  job ids in `drive_auto_built` (button presses are added too, so the auto path never repeats them). The old Cover Letter / Tailored CV buttons were removed; presses on old cards
  (`cover_`/`cv_`) also start the on-demand build. Enricher pre-generation is off
  (`--cover-letter-threshold` / `--tailored-cv-threshold` default 0).
  Ids too long for Telegram's 64-byte callback data (sha256 ids of non-LinkedIn jobs) get no
  buttons, otherwise Telegram rejects the whole message.
- Press → Vercel webhook (`web/src/app/api/telegram/webhook`, `callback_query`) dispatches
  `drive-pack.yml` with `GH_PAT`. Polling fallback: `worker.py` dispatches it with the
  workflow's `GH_TOKEN` (job-alert.yml has `actions: write`).
- `cloud/drive_pack.py`: tailored CV PDF (cv_builder) + Groq cover letter from master-CV facts
  only (rejected if it adds numbers not in the CV/job post, or has placeholders; 2 tries) →
  owner's Apps Script web app (`apps_script/JobFolders.gs`) creates
  `My Drive/Job Applications/<Company> - <Title> (<date>)` with the PDF, the letter as a Google
  Doc and the job description; bot replies with the folder link. No workflow artifacts (public repo).
  If Drive is not connected or the upload fails, the CV PDF + letter are sent to the Telegram chat instead.
- Drive connected 2026-12-20 (owner deployed the Apps Script and set `DRIVE_WEBAPP_URL` +
  `DRIVE_UPLOAD_TOKEN`; first upload OK at 11:0x UTC). Letter model order: gpt-oss-120b →
  gpt-oss-20b (separate Groq quotas; the enricher often uses up 120b). CV tailoring
  (`cv_builder.TAILOR_MODELS`) has the same fallback. Rejected letters log the reason only.
- The bot is in POLLING mode (no Telegram webhook; checked 2026-12-20 with Drive Pack input
  `check_telegram`). Presses are handled by the cloud Fast Lane (`cloud/button_presses.py`,
  every ~15 s between cycles, GH_TOKEN in fastlane-cloud.yml): it only peeks at getUpdates
  (offset 0, never confirms) and records handled callback ids in bot_state
  `drive_button_handled`, so worker.py still gets every update and never builds twice.
  The PC worker (if it runs old code) may consume presses first; update the PC checkout.
  Drive Pack inputs: `send_card` (resend a card with buttons), `check_telegram`.

## LinkedIn posts (jobs announced in posts, built 2027-01-02)
- Owner request (voice call, relayed from another chat): find jobs people post in ordinary LinkedIn
  posts, as a separate feature that can be switched off, same Telegram cards, an Email button that
  drafts (never sends) a Gmail email with a tailored CV. Owner chose: web search API, the existing
  Apps Script for drafts, reworded bullets with checks.
- `cloud/linkedin_posts.py` via `.github/workflows/linkedin_posts.yml` (every 3h at :41, plus manual).
  Serper.dev Google search (`SERPER_API_KEY` secret; free 2,500 searches, about 7 weeks at 6 per run)
  for `site:linkedin.com/posts` + hiring words + `setting_fast_keywords` (groups of 5) + UAE/Egypt/Oman,
  last 24h. Reads the public post page (JSON-LD articleBody; the snippet when LinkedIn blocks it; no
  proxy on purpose, pages are large), posting time from the post id (`id >> 22` = epoch ms). Keeps
  hiring posts with a keyword in a target country; Groq gpt-oss-20b names title/company/city.
- Stored in `jobs` with source `LinkedIn Post`, job_id `post_<post id>`, the post text as
  `description`; then `enricher.py --job-ids --alert --prefer-cloud` scores and alerts them (the
  enricher uses the stored text for `post_` ids instead of fetching a job page). The gap monitor
  ignores this source. Auto CV packs (>= 6) apply to these jobs too.
- Switch: bot_state `setting_posts_enabled` (default on; "0" = off), `setting_posts_max_queries`
  (default 6). Counts in `linkedin_posts_last`. Does nothing until `SERPER_API_KEY` exists.
- Email button (`email_<job_id>`, only on post cards whose text has an address) -> drive-pack.yml
  `mode: email` -> `drive_pack.py --email`: tailored CV with `cv_builder.tailor(reword=True)` (bullets
  may be reworded; a rewrite is dropped if it adds a number not in that bullet or a capitalised term
  not in the master CV; contact, employers, dates, education, certifications never change) + a short
  Groq email from CV facts only -> Apps Script `action: "draft"` -> `GmailApp.createDraft` with the PDF.
  Never sends. No em dashes in the email or reworded CV text (`cv_builder.no_dashes`).
- Owner actions to switch it on: (1) Serper.dev key as the `SERPER_API_KEY` repository secret;
  (2) update the Apps Script (new `JobFolders.gs`, run `authorize` for Gmail, Manage deployments ->
  New version; steps in `apps_script/README.md`).

## Improver (daily scout for free job sources, built 2027-01-02)
- Owner request (voice call, relayed): an agent that keeps finding free tools, repos and features
  that find jobs faster and deeper (UAE, Middle East, Europe), checks each can really be added, and
  sends a shortlist to approve. Free only, low AI tokens, nothing added without approval.
- `cloud/improver.py` via `.github/workflows/improver.yml` (daily 05:37 UTC = 09:37 UAE; input
  `dry_run`). Uses NO AI: (1) live test call to each free source in `cloud/improver_catalog.json`
  (job APIs, public job pages, company career-site APIs like Greenhouse/Lever/Ashby/SmartRecruiters,
  plus technique ideas such as Workday career sites and public Telegram channels), counting jobs and
  IT jobs; (2) GitHub repo search (free API) ranked by stars, activity in the last 30/180 days,
  permissive licence (GPL/none dropped), Python, sites and Gulf regions mentioned.
  Known sources (`already_have`) and already shown ideas are left out (an unanswered one may return
  after 14 days). Up to 5 ideas (max 3 per kind) go to Telegram with ✅/❌ buttons, plus a line of
  jobs found per source in the last 24h.
- Presses `impok_<key>` / `impno_<key>` are handled by `button_presses.handle_improver` (Fast Lane
  peek, worker fallback; same handled-ids list). Approved ideas become GitHub issues labelled
  `improver` on the next run; a build session implements them as separate switchable sources.
  State in bot_state `improver_ideas`; off switch `setting_improver_enabled` = 0. Add sources to the
  catalog JSON (stable ids). Webhook mode (not used now) would not see these presses.

## Planned work (not started)
Code cleanup plan (owner asked for plan first): stage 0 inventory → 1 tidy root
(docs/, dead files like empty `gh`, `check_scores.py`, tracked `tsbuildinfo`) →
2 pytest + CI → 3 split `enricher.py`/`worker.py`/`db.py` into packages with
compat shims → 4 web review → 5 Windows paths (needs PC session) → 6 security.
Open questions to owner: PR per stage? Still use `linux/`, Railway (`railway.toml`,
`runner.py`), Oracle VM script, `dashboard.py`, `telegram_linkedin_ai_assistant.py`?

## Environment lessons (cloud sessions)
- GitHub GraphQL is blocked; use `gh api` REST. Repo **settings/secrets/variables
  and Actions log downloads are blocked** → record diagnostics in `bot_state`
  and read them with the Supabase MCP tool instead.
- A routine that creates a fresh session per fire has no repo access; bind
  routines to a persistent session created with the repo as `source_url`.
- Foreground `sleep` is blocked; use an `until` loop with a time bound.
- The cloud sandbox cannot reach linkedin.com (proxy 403), so test LinkedIn
  behaviour via a workflow run + `bot_state` diagnostics.

## Decision log
- 2026-10-07: Telegram secret resynced; scan timeout 12→25 min; Groq model → gpt-oss-120b.
- 2026-10-08: Gap monitor built; 1h rule; newest-first scan; fast-lane catch-up.
- 2026-10-10: Cloud fast lane added (fixes GitHub cron throttling); BOM fix;
  gap-fixer moved to persistent session; fast keywords expanded to 17.
- 2026-10-11: "expired" alerts traced to fake template listings; enricher now
  skips them and closed postings.
- 2026-10-10: GitHub skipped every hourly fast-lane cron and the 12:15/15:15
  gap-monitor crons, so fast-lane runs now self-dispatch their successor; the
  gap-fixer dispatches Gap Monitor when its last run is >4h old.
- 2026-10-10: Fast-lane window 15 → 60 min: with f_TPR=r900 only ~1 of 34
  queries returned anything, and UAE jobs matching fast keywords (posted while
  the fast lane ran) were only caught by the next main scan, because LinkedIn
  lists jobs in search later than their posting time.
- 2026-10-11: Issue #9 closed: no new >1h detections in the 3 gap-monitor runs
  after the 60-min window; fast-lane self-handover confirmed (22:08, 03:53).
- 2026-10-11: Issue #10 closed (not fixable): 5 UAE/Egypt jobs surfaced in
  LinkedIn search 6-28h after their stated posting time (several 24h-window main
  scans missed them, then one scan found all 5). Median LinkedIn lag is now 0.0h.
  Pattern to recognise: many jobs first collected by the same scan + earlier
  scans in the window = LinkedIn late listing, not our miss.
- 2026-10-12: Issue #11: fast lane default locations += Oman (an Oman job waited
  for the main scan). 2 jobs were LinkedIn late listings (5 earlier scans missed);
  "Front Desk ... Customer Service" (not IT) and a German-language Service Desk
  job were loose keyword matches, not misses.
- 2026-10-14: Owner approved adding `Information Security` to fast keywords (issue #15).
- 2026-10-15: Issue #18 closed (not fixable): 3 UAE jobs reached us only through LinkedIn job-alert
  emails (Gmail/LinkedIn); the fast lane and 4-5 main scans never got them from guest search. 1
  more was listed in search >1h after posting. The fast lane was running and covered all 4.
- 2026-10-15: Issue #19 closed: 3 non-fast-keyword UAE jobs (Enterprise Architect, Accounts
  Receivable, Front Desk) waited for the throttled main scan (05:24 → 09:47). Not a fast-lane miss.
- 2026-10-15: Issue #20 closed: 3 more email-only late listings (as #18), 1 Cairo late listing,
  3 non-fast-keyword titles waiting for the main scan. Email-only late listings now recur every day.
- 2026-10-15: Issue #21 closed: 1 email-only late listing + 2 Cairo finance jobs waiting for the main scan.
- 2026-10-16: Issue #22 closed: 4 more email-only late listings (UAE/Cairo); auto-added keyword `Technology Service Desk`.
- 2026-10-16: Issue #23 closed: email-only `IT Specialist` job (keyword auto-added to scan keywords) + 1 finance late listing.
- 2026-10-16: Issue #24 closed: 3 LinkedIn late listings (loose IT/Network Engineer matches).
- 2026-10-17: Issue #25 closed: 7 LinkedIn late listings (4-8 scans missed each), mostly loose IT Engineer matches.
- 2026-10-17: Issue #26 closed: 1 LinkedIn late listing (Help Desk Assistant, 6 scans missed).
- 2026-10-17: Issue #27 closed: 1 LinkedIn late listing (Senior Technical Support Engineer, 8 scans missed).
- 2026-10-18: Issue #28 closed: 1 LinkedIn late listing (HR Systems Administrator, not IT; 10 scans missed).
- 2026-10-18: Issue #29 closed: 5 LinkedIn late listings (7-9 scans missed each); IT Manager keyword_gap left alone (owner rule).
- 2026-10-19: Issue #30 closed: 5 non-target titles (manager, C++, finance, instructor) waited for a 7h main-scan gap.
- 2026-10-20: Issue #31 closed: 4 LinkedIn late listings (loose IT Engineer / reposted) + 1 finance job waiting for the main scan.
- 2026-10-20: Issue #32 closed: 5 LinkedIn late listings (5-6 scans missed) + 3 finance jobs waiting for the main scan.
- 2026-10-20: Issue #33 closed: 13 LinkedIn late listings (4-6 scans missed, mostly loose IT Engineer) + 6 finance jobs waiting for the main scan.
- 2026-10-21: Issue #34 closed: 1 LinkedIn late listing (Technical Solution Architect, 7 scans missed).
- 2026-10-21: Issue #35 closed: 2 LinkedIn late listings + 1 email-only IT Administrator job (keyword auto-added to scan keywords).
- 2026-10-22: Issue #36 closed: 6 LinkedIn late listings + 9 non-fast-keyword jobs (finance, BIM, legal) waiting for the main scan + 1 IT Systems Administrator 2h (fast lane running; likely late in search). Manager keyword_gap left alone.
- 2026-10-22: Issue #37 closed: 1 finance job (1.0h) waiting for the main scan.
- 2026-10-22: Issue #38 closed: 9 LinkedIn late listings (4-7 scans missed, IT Officer/Support/Engineer) + IT Project Manager keyword_gap left alone.
- 2026-10-22: Issue #39 closed: 2 LinkedIn late listings (Assistant Manager cloud/infra, Accounts Payable); no fix needed.
- 2026-10-22: Issue #40 closed: 2 LinkedIn late listings (Infrastructure System Engineer 6 scans missed, Cloud Engineer).
- 2026-10-23: Issue #41 closed: 3 LinkedIn late listings (Solutions Architect, Accounts Payable, Database Administrator; 2-3 scans missed).
- 2026-10-23: Issue #42 closed: 2 LinkedIn late listings (Senior Network Engineer, IT Specialist; 3 scans missed).
- 2026-10-23: Issue #43 closed: 4 LinkedIn late listings, 2 manager titles left alone, finance + Cyber Security Engineer waiting for the main scan. Proposed adding `Cyber Security` to fast keywords (owner decision).
- 2026-10-23: Issue #44 closed: 9 LinkedIn late listings (1-6 scans missed; loose IT Engineer/Infrastructure matches, 3 Azure posts in one batch).
- 2026-10-23: Issue #45 closed: 2 LinkedIn late listings (IT System Administrator 6 scans missed, IT Sales Specialist).
- 2026-10-24: Issue #46 closed: 1 LinkedIn late listing (Accounts Payable, 3 scans missed).
- 2026-10-24: Issue #47 closed: 3 LinkedIn late listings + 1 System Administrator at 1.1h (fast keyword, fast lane running; borderline, watch for repeats).
- 2026-10-24: Issue #48 closed: 1 finance repost (Accounts Payable Supervisor) listed late; no fix.
- 2026-10-24: Issue #49 closed: 3 LinkedIn late listings, 2 email-only keyword_gaps (manager title; one-word Technician, not added), 1 finance job waiting for the main scan.
- 2026-10-25: Issue #50 closed: 3 LinkedIn late listings (3-8 scans missed) + IT Manager keyword_gap left alone.
- 2026-10-25: Issue #51 closed: finance + Senior Cloud Engineer (Egypt) waited for a 5h main-scan gap. Proposed adding `Cloud Engineer` to fast keywords (owner decision).
- 2026-10-26: Owner approved ("do it") adding `Cloud Engineer` and `Cyber Security` to fast keywords (#43, #51); written to bot_state.
- 2026-10-26: Owner chose proxy for the main scan only; removed LINKEDIN_PROXY from fastlane-cloud.yml to keep a residential proxy at ~1-3 GB/month.
- 2026-10-26: Issue #52 closed: 2 LinkedIn late listings (one probe_blocked single empty probe) + Executive IT Specialist at 1.0h (borderline, 2nd case after #47).
- 2026-10-26: Issue #53 closed: 3 LinkedIn late listings (Cloud/Network Security Engineer, C++) + 1 finance job waiting for the main scan.
- 2026-10-26: Issue #54 closed: 2 LinkedIn late listings (Cloud Support/SysAdmin 7 scans missed, Data Architect).
- 2026-10-27: Issue #55 closed: 4 LinkedIn late listings (several reposts of #45/#51/#52 jobs) + 1 IT Sales repost at 1.0h.
- 2026-10-27: Issue #56 closed: 5 LinkedIn late listings (2-5 scans missed; System/Network Engineer, InfoSec, IT Ops).
- 2026-10-27: Issue #57 closed: 1 reposted listing (IT Channels Engineer, loose IT Engineer match) listed late.
- 2026-10-28: Issue #58 closed: 2 LinkedIn late listings (DevOps/Cloud Engineer, Dynamics developer).
- 2026-10-28: Issue #59 closed: 9 LinkedIn late listings (3-5 scans missed, mostly fast-keyword IT Support/System Engineer titles, one batch) + 2 email-only keyword_gaps (auto-added `Information Technology Technician`). Gap Monitor crons 08:15/11:15 skipped by GitHub.
- 2026-10-28: Issue #60 closed: 3 LinkedIn late listings (IT Engineer/Administrator, 5 scans missed) + 3 finance jobs waiting for a 6.5h main-scan gap.
- 2026-10-29: Issue #61 closed: 1 LinkedIn late listing (Quality Systems Engineer, non-IT loose IT Engineer match). Gap Monitor 23:15 cron skipped by GitHub.
- 2026-10-29: Issue #62 closed: 1 LinkedIn late listing (IT Category Buyer, procurement; 3 scans missed). Gap Monitor 03:15 cron skipped by GitHub.
- 2026-10-29: Issue #63 closed: 6 email-only late listings (fast-keyword IT titles, UAE/Cairo, all collected at 12:01 from job-alert emails; 3-5 scans + fast lane never saw them in search). Gap Monitor 12:15/15:15 crons skipped.
- 2026-11-03: Owner asked to fix the Supabase "RLS Disabled in Public" alert: RLS enabled on `telegram_claude_history` (no policies; only service_role uses it). Migration in `cloud/migrations/`. Gap-fixer runs paused since 2026-10-30 (owner said "Stop"); issue #65 still open.
- 2026-11-22: Easy Apply upgraded to answer any form question (saved answers → rules → Groq), stop with `needs_input` instead of guessing, and fixed the workflow's missing `supabase` install. Gap-fixer still paused.
- 2026-11-22: Tailored CV per job in the owner's resume design, uploaded during Easy Apply (master CV in private `cv_master` table).
- 2026-11-22: Security audit: GitHub PAT found in public APKs (owner to revoke); app now uses a server route for GitHub.
- 2026-11-23: Owner approved and DB lockdown phase 1 applied. Gap-fixer resumed ("resume").
- 2026-11-23: Issue #65 closed: 275 late jobs from Oct 30 – Nov 22 (paused period). ~190 LinkedIn late listings (not fixable), 33 finance jobs waiting for the main scan, 26 loose IT matches waiting for the main scan, 20 keyword_gaps (mostly manager titles). Proposed: `Accounts Payable` + `Accounts Receivable` to fast keywords, `IT Technician` to scan keywords (owner decision). Issue #64 was closed before the pause (details not logged).
- 2026-11-23: Issue #66 closed: 6 LinkedIn late listings (loose IT/System Engineer matches, 13-25h, fast lane running) + Accounts Payable and a telecom PM waiting for a 10h main-scan gap. Gap Monitor 15:15 cron skipped.
- 2026-11-24: Issue #67 closed: 2 LinkedIn late listings (loose IT Engineer, 23-31h), Solution Architect late pickup, a manager title left alone, and Junior Accounts Payable waiting for an 11.5h main-scan gap.
- 2026-11-24: Issue #68 closed: 1 LinkedIn late listing (second listing of the Revolut graduate InfoSec job from #67).
- 2026-11-24: Issue #69 closed: 9 LinkedIn late listings in one batch (fast-keyword UAE IT titles, 21-27h, all collected by the 10:36 scan; fast lane running) + 4 non-fast titles (2 manager, BIM, Accounts Payable) waiting for a 9.5h main-scan gap.
- 2026-11-25: Issue #70 closed: 7 LinkedIn late listings (20-38h, fast lane running), an IT Manager keyword_gap left alone, 3 non-fast titles waiting for a 10h main-scan gap.
- 2026-11-25: Issue #71 closed: 7 LinkedIn late listings (15-28h, fast lane running) + 4 non-fast titles (IT QA, Accounts Receivable, Data Architect, DevOps) waiting for a 9.8h main-scan gap.
- 2026-11-26: Issue #72 closed: 5 LinkedIn late listings (22-35h, incl. a 3-post Talentmate batch; fast lane running) + Systems Architect keyword_gap (also listed late).
- 2026-11-26: Issue #73 closed: 14 LinkedIn late listings (14-33h, incl. 2 keyword_gaps; fast lane running) + 4 jobs (Network & Security Engineer, D365, ICT Security, Accounts Receivable) waiting for a 9.8h main-scan gap.
- 2026-11-27: Issue #74 closed: 1 Solution Architect (Salesforce) late pickup, listed late + 8.8h main-scan gap (non-fast keyword).
- 2026-11-27: Issue #75 closed: second listing of the Salesforce Solution Architect job from #74.
- 2026-11-27: Issue #76: the Salesforce job of #74/#75 (same job id 4470659508) was re-reported each run. Root cause: `gap_monitor_handled` kept only the 500 highest ids, so jobs still in the window were dropped and re-flagged. Fixed: `_merge_handled` always keeps the current findings, cap 3000 (test in `cloud/tests/test_gap_monitor.py`).
- 2026-11-27: Issue #77 closed: 8 LinkedIn late listings (21-30h, 3 manager titles left alone; fast lane running) + Accounts Receivable and OT Cyber Security waiting for a 9.9h main-scan gap. Handled-ids fix verified (511 ids stored, Salesforce job included).
- 2026-11-28: Issue #78 closed: 3 new (F5 Security Engineer late listing, a manager title, Accounts Receivable in an 8.2h main-scan gap); 10 older findings stayed quiet, confirming the #76 fix.
- 2026-11-29: Issue #79 closed: 3 Accounts Receivable jobs (1-6h) waited for a 7.7h main-scan gap (fast lane running). Gap Monitor 02:15/05:15 crons skipped.
- 2026-11-29: Issue #80 closed: 3 LinkedIn late listings (Solutions Architect, ICT/Security Engineer, IT Solutions Analyst; 20-28h, 2-3 scans missed; fast lane running).
- 2026-11-30: Issue #81 closed: Solutions Architect (2h) waited for a 6.1h main-scan gap (not a fast keyword; fast lane running). Proposed `Solutions Architect` as a fast keyword (owner decision; recurring since #67).
- 2026-11-30: Issue #82 closed: InfoSec Analyst LinkedIn late listing (23h, 3 scans missed) + 2 Financial Reporting jobs (2h) waiting for an 8.7h main-scan gap.
- 2026-12-01: Issue #83 closed: 4 LinkedIn late listings (15-41h, incl. an IT PM manager title left alone) + a loose-match Telecom Engineer waiting for a 13.2h main-scan gap (09:44 → 22:55, longest so far).
- 2026-12-01: Issue #84 closed: 2 Egypt bank LinkedIn late listings (22-25h, after a 12.6h main-scan gap 22:55 → 11:30) + Junior Accounts Receivable (1h) waiting for the main scan.
- 2026-12-02: Main scan not run by GitHub for 19h (11:30 → next day); gap-fixer dispatched it once at 06:21. Proposed (owner decision): fast-lane handover dispatches the main scan when the last one is >6h old.
- 2026-12-02: Issue #85 closed: 13 LinkedIn late listings (24-51h, mostly fast-keyword titles, collected by the 06:21 manual scan; fast lane healthy, 0 errors; probe_blocked = gap-monitor probe only) + manager/AR/AP titles waiting for the main scan.
- 2026-12-02: Issue #86 closed: 2 LinkedIn late listings (Senior SysAdmin 26h, IT Ops Engineer 21h; fast lane running).
- 2026-12-03: GitHub cron almost stopped (main scan 24h without a run, Gap Monitor 18h; only Daily Digest fired since 17:07). Gap-fixer dispatched the main scan + Gap Monitor once at 09:21. Fast lane unaffected (self-dispatch). `fix scan` proposal still waiting on owner.
- 2026-12-03: Issue #87 closed: 14 late jobs after the cron outage (10-30h LinkedIn late listings/late pickups, 2 at 4-6h, 3 manager titles left alone); GitHub cron working again from 11:46.
- 2026-12-04: GitHub cron outage again (no scheduled runs 18:46 → 06:20 except Daily Digest); main scan 18.5h old, gap-fixer dispatched it once at 06:21. Second night in a row.
- 2026-12-04: Issue #88 closed: 3 LinkedIn late listings (NOC/System Assurance/DevOps, 22-34h) + an IT Manager keyword_gap left alone.
- 2026-12-05: Issue #89 closed: 4 Help AG Security Engineer posts listed late as one batch (23h, loose IT Engineer matches, 3 scans + fast lane missed). Cron normal overnight.
- 2026-12-06: Issue #90: gap monitor auto-added the broken keyword `and Process Coordinator` (from "IT Operations and Process Coordinator"). Fixed `_suggest_keyword` to reject phrases containing a connector word (test added). The bad keyword was removed from `setting_keywords` on 2026-12-20. Other findings: 3 LinkedIn late listings (16-31h) + Network & Security Lead (7.4h) waiting through an 8.2h main-scan gap (02:40 -> 10:54).
- 2026-12-06: Issue #91 closed: 1 LinkedIn late listing (Senior Network Engineer, fast keyword, 11h; fast lane + 10:54 scan missed it). GitHub cron paused ~5h (13:19 → 18:33), main-scan gap 10:54 → 19:00 (8.1h).
- 2026-12-07: Issue #92 closed: SAP Solution Architect late listing (17h, 2 scans missed) + Accounts Receivable (2h) waiting for a 6.1h main-scan gap. Both recurring non-fast titles; the `do it` fast-keyword proposal is still pending.
- 2026-12-07: GitHub cron paused 03:15 → 09:41 (main-scan gap 01:06 → 09:45, 8.6h); gap-fixer dispatched Gap Monitor at 09:20. Issue #93 closed: 2 LinkedIn late listings (Senior IT Specialist 22h, Azure/M365 Administrator 15h; 2 scans missed each).
- 2026-12-08: GitHub cron stopped 14:59 → 23:22 (main-scan gap 09:45 → 23:22, 13.6h). Issue #94 closed: Accounts Payable (7h) + a non-IT Estimation Manager (12h) waited through that gap; Manager IT (Network) late listing left alone (manager title).
- 2026-12-08: Issue #95 closed: 7 LinkedIn late listings (14-27h) all first collected by the 08:22 scan (1-2 scans + fast lane missed; Cloud Engineer/InfoSec/Infrastructure titles; 5 probe_blocked = gap-monitor probe only).
- 2026-12-09: Issue #96 closed: 5 LinkedIn late listings (20-32h) + Financial Reporting/Accounts Receivable waiting through a 12.3h main-scan gap (08:22 → 20:39) + IT Support Analyst (Tony Blair Institute, 3h, fast keyword, fast lane running; location not checked, likely outside UAE/Egypt/Oman). Watch for repeats of fast-keyword scan_gaps.
- 2026-12-09: GitHub cron stopped 07:55 → 16:20 (main-scan gap 05:03 → 18:51, 13.8h). Issue #97 closed: 10 LinkedIn late listings (25-37h, all first collected by the 18:51 scan; some outside target countries) + 2 loose non-IT matches waiting for the main scan.
- 2026-12-11: GitHub cron mostly stopped 11:05 → 01:19 (main-scan gap 07:57 → 01:19, 17.4h, longest this week). Issue #98 closed: 4 LinkedIn late listings (22-38h) + 2 Accounts Receivable and 1 Financial Reporting job (13-14h) waiting through that gap + Cybersecurity Engineer (17h; fast keyword is `Cyber Security`, one-word spelling: watch for repeats).
- 2026-12-11: GitHub cron near-silent 05:48 → 16:34 (main-scan gap 01:19 → 16:34, 15.3h). Issue #99 closed: 7 LinkedIn late listings (17-33h, some fast-keyword titles; fast lane running) + 3 finance/manager titles waiting through that gap.
- 2026-12-12: Main-scan gap 16:34 → 08:24 (15.8h). Issue #100 closed: 5 LinkedIn late listings (19-29h, all first collected by the 08:24 scan) + 2 US jobs outside the target countries (GovCIO SysAdmin, Miami IT Manager).
- 2026-12-13: Main-scan gaps 08:24 → 00:22 (16h) and 00:22 → 13:41 (13.3h). Issue #101 closed: 6 LinkedIn late listings (11-25h, fast-keyword IT/Network titles, all first collected by the 13:41 scan; Fast Lane running) + Accounts Payable (5h) waiting for the main scan.
- 2026-12-15: Main-scan gap 04:37 → 21:35 (17h). Issue #102 closed: 7 LinkedIn late listings (21-39h, incl. a 4-job batch posted together; all first collected by the 21:35 scan; Fast Lane running) + an Accounts Receivables Manager (manager title, left alone).
- 2026-12-15: Main-scan gap 21:35 → 15:20 (17.8h; gap-fixer dispatched the 15:20 scan). Issue #103 closed: 14 new (10 LinkedIn late listings incl. a 4-post Talentmate batch, 3 non-fast titles waiting through the gap, an IT Manager keyword_gap left alone); 8 rows were #102 repeats still in the window.
- 2026-12-16: Main-scan gap 15:40 → 07:28 (15.8h). Issue #104 closed: 1 new (Accounts Receivable Specialist, 15h, waiting through that gap; non-fast keyword, recurring).
- 2026-12-16: Main-scan gap 07:28 → 18:16 (10.8h). Issue #105 closed: 9 LinkedIn late listings (18-38h, incl. a 3rd Talentmate batch; fast-keyword titles, Fast Lane running) + Solution Architect/Accounts Receivable waiting through the gap + 2 manager keyword_gaps left alone.
- 2026-12-17: Issue #106 closed: 4 new, all late listings or non-target titles (Jobgether DevOps 12h, FedEx aviation MD, Crewlia remote Director + IT Manager left alone). Main scan ran on time overnight (00:19, 06:10).
- 2026-12-17: Issue #107 closed: 8 new (7 LinkedIn late listings 12-31h, 1-3 scans missed each, fast-keyword IT titles; Accounts Payable Section Head 4h waiting for the main scan). Main scan on time all day.
- 2026-12-17: Issue #108 closed: 5 new; auto-added `IT Project Coordinator` to scan keywords (kept), Oman Cloud Engineer late listing (34h, 4 scans + Fast Lane missed), 4th Talentmate batch (AR + Systems Engineer, 18h), an IT Project Manager left alone.
- 2026-12-18: Issue #109 closed: 3 new (Solution Architect late listing 42h, 5 scans missed; Talentmate navigation engineer 22h, non-IT loose match; a Senior IT Manager keyword_gap left alone).
- 2026-12-18: Owner approved `fix scan`: every Fast Lane run (about every 5h45m) now starts the main scan when the newest one is >6h old and none is queued/running, so GitHub cron outages can no longer leave 10-18h main-scan gaps. Costs a few extra proxied main scans per day.
- 2026-12-18: Issue #110 closed: 1 new (ICS Cyber Security Engineer, 2h, fast keyword, Fast Lane running; short LinkedIn listing delay, main scan on time). `Start main scan if stale` step verified on the 06:46 Fast Lane run (scan 5.2h old, correctly skipped).
- 2026-12-18: Issue #111 closed: 8 new (5 LinkedIn late listings 26-55h, 5 scans missed each, incl. a Swiss posting and a Head-of title; 5th Talentmate batch 13h; non-fast Infrastructure Strategy Specialist 3h waiting through a 6.7h main-scan gap, stale-scan step correctly skipped at 5.4h).
- 2026-12-19: Issue #112 closed: 7 new, all LinkedIn late listings (18-36h, 3-5 scans + Fast Lane missed; IT Specialist/Service Desk/Admin/Infrastructure titles, 6th Talentmate batch). Main scan on time (13:47, 18:26, 22:18).
- 2026-12-19: Issue #113 closed: 4 new (IT Manager keyword_gap left alone; IT Technician 20h + Help Desk 14h LinkedIn late listings, 3-4 scans missed; Remote IT Technician 7h, 1 scan missed). Gap Monitor 06:15/09:15 crons skipped, dispatched at 09:20.
- 2026-12-19: Issue #114 closed: 2 LinkedIn late listings (ZainTECH M365 engineer 31h, Grosvenor House IT Officer 30h; 6 scans + Fast Lane missed). Main scan on time all day.
- 2026-12-20: Issue #115 closed: 1 LinkedIn late listing (Anotech DevOps Integration Engineer 15h, loose IT Engineer match, 4 scans + Fast Lane missed). Gap Monitor 06:15/09:15 crons skipped, dispatched at 09:20.
- 2026-12-20: Owner chose "Allow Supabase update": added `Accounts Payable`, `Accounts Receivable`, `Solutions Architect`, `Financial Reporting` to `setting_fast_keywords` (24 total). Recurring non-fast titles since #65/#81. The Fast Lane reads the setting every cycle, so it applies without a restart.
- 2026-12-20: Owner chose "Remove broken keyword": removed `and Process Coordinator` from `setting_keywords` (47 left).
- 2026-12-20: Owner asked for a Telegram button that builds a tailored CV + cover letter in a Google Drive folder per job; chose Apps Script access and a Google Doc letter. Built the Drive pack (see section).
- 2026-12-20: Owner: "button when I press, not automatic" → one 📁 CV + Cover Letter button per card, old draft buttons removed, enricher auto cover letters / tailored CVs off by default.
- 2026-12-20: No alerts 10:49 → 14:30: Groq gpt-oss-120b quota ran out (my Drive Pack test runs + all-day scoring), so the Fast Lane left new jobs unscored and the scheduled enricher (no --alert) scored them later silently. Fixed: `enricher.cloud_score` falls back to `FALLBACK_CLOUD_MODEL` gpt-oss-20b on a daily-quota 429. Added enricher.yml input `job_ids` (score + alert, recovery). Missed jobs re-sent.
- 2026-12-20: Owner: Egypt jobs must use the Egyptian phone + address → `contact_by_country` support added (cv_builder.localize / local_contact).
- 2026-12-20: Owner: CV file name is only '<First Last> Resume.pdf' (no job title / company), for Drive, Telegram and Easy Apply uploads (`cv_builder.file_name`).
- 2026-12-20: Issue #116 closed: 1 LinkedIn late listing (UAE Accounts Payable 9h; 13:50 scan missed it, 17:58 scan caught it; title is a fast keyword since today). Gap Monitor 20:15 cron skipped, dispatched at 21:20.
- 2026-12-21: Owner gave the Egyptian contact; `contact_by_country.Egypt` in cv_master is complete (address, phone, city; values only in the DB). Allianz Egypt pack rebuilt.
- 2026-12-21: Issue #117 closed: 1 borderline (AR & Billing Team Leader 1.0h, fast keyword, Fast Lane running; short LinkedIn listing delay). GitHub cron quiet 06:14 → 12:21; dispatched main scan + Gap Monitor by hand.
- 2026-12-21: Issue #118 closed: 4 new (Allianz SysAdmin late listing 23h; Iran job outside targets; Junior IT Specialist Dubai 4h waiting for the main scan through a 6h cron gap; AR Officer 1.0h borderline). Proposed `IT Specialist` as a fast keyword (owner decision, recurring).
- 2026-12-21: Issue #119 closed: Cairo Senior Accounts Receivable LinkedIn late listing (6h; fast keyword, Fast Lane running, 12:21 scan missed it) + ZainTECH Security Analyst Dubai (2h, not a fast keyword, waited for the 15:36 scan). Proposed `Security Analyst` as a fast keyword (owner decision). Cron quiet after 15:36; dispatched main scan + Gap Monitor at 21:20.
- 2026-12-22: Issue #120 closed: 1 LinkedIn late listing (EDGE MBSE Senior Engineer, Abu Dhabi, 4h; loose non-IT match, 21:21 scan missed it, 22:43 caught it). Gap Monitor 01:15 cron skipped, dispatched at 03:20.
- 2026-12-22: Issue #121 closed: 1 LinkedIn late listing (Manpower IT Sales Specialist, Dubai, 9h; loose match, 2 scans missed, 03:32 caught it). Main scan dispatched at 09:20 (cron quiet 5.8h).
- 2026-12-22: Issue #122 closed: 5 email-only late listings (Gmail/LinkedIn, 19-24h, UAE/Cairo IT titles; 4 scans + Fast Lane never saw them in search) + Specialist - IT Support Abu Dhabi LinkedIn late listing (18h). Gap Monitor 09:15 cron skipped, dispatched at 12:20.
- 2026-12-22: Issue #123 closed: 2 Cairo LinkedIn late listings (naqla Technical Support Engineer 9h, fast keyword, Fast Lane running; Sonata Purview Customer Engineer 8h; 10:42 scan missed both, 17:42 caught them) + 1 email-only Qatar job outside targets. Gap Monitor 19:15 cron skipped, dispatched at 21:20.
- 2026-12-23: Issue #124 closed: 3 email-only late listings (Gmail/LinkedIn, 21-25h; Servme IT Admin + TalentOne Cybersecurity Dubai, Property Finder IT Support Cairo; fast-keyword titles, 5 scans + Fast Lane never saw them in search). Gap Monitor 09:15 cron skipped, dispatched at 12:20.
- 2026-12-23: Main scan dispatched at 15:20 (cron quiet 6.1h). Issue #125 closed: 2 email-only late listings (ENEC System Engineer, BYD Technical Support; 24-31h) + 2 LinkedIn late listings (Happiest Minds Infrastructure Engineer 23h, 4 scans missed; Help AG Security Analyst Dubai 15h, 2nd case after #119, keyword proposal still pending). Gap Monitor 16:15 cron skipped, dispatched at 18:20.
- 2026-12-24: Issue #126 closed: Mina Logistics AR Specialist Egypt LinkedIn late listing (6h; fast keyword, Fast Lane running, 21:35 scan missed it) + Dicetek AR Officer Sharjah 1.0h borderline (abbreviated title, caught by the 01:51 scan). Gap Monitor 04:15 cron skipped, dispatched at 06:20.
- 2026-12-24: Issue #127 closed: 2 email-only late listings (Buna IT Operations Officer, edari Site IT Support; Abu Dhabi, 22-25h) + FR Consultancy Enterprise Architect (3h, non-fast keyword, waited for the 07:58 scan). All workflows on time.
- 2026-12-24: Issue #128 closed: 6 email-only late listings (UAE IT titles, 27-33h; auto-added `IT Systems Analyst`) + 4 jobs collected by the 15:20 manual scan after a 7.4h main-scan gap (07:58 → 15:20): ERP Solutions Architect + Crewlia infra engineer (late listings, 8-9h), EgyBell AppSec Engineer Cairo 6.7h and SOC Analyst 2h (scan_gap). Root cause of the gap: the stale-scan check ran only at Fast Lane run start (10:49, scan 2.9h old). Fix: the Fast Lane now repeats the >6h check every hour during the run, extending the owner-approved `fix scan`.
- 2026-12-25: Issue #129 closed: 1 Parsons Infrastructure BIM Manager (manager, non-IT; left alone). Hourly stale-scan check verified in the 22:21 Fast Lane run (checks at 22:21 and 23:21, correctly skipped). Gap Monitor 21:15 cron skipped, dispatched at 00:20.
- 2026-12-25: Hourly stale-scan check started the main scan by itself at 07:07 (6.2h old), the first live trigger. Issue #130 closed: 3 Abu Dhabi LinkedIn late listings (SysAdmin, Linux System Engineer, an IT Infra & InfoSec Manager left alone; 17-24h, 4-6 scans + Fast Lane missed, all first collected by the 07:21 scan).
- 2026-12-25: Owner chose "Add both keywords": added `IT Specialist` (#118) and `Security Analyst` (#119, #125) to `setting_fast_keywords` (26 total). Applies from the Fast Lane's next cycle.
- 2026-12-25: Issue #131 closed: 7 email-only late listings (UAE IT titles, 17-32h; 2 manager titles left alone). Hourly stale-scan check started the main scan again at 13:54. Gap Monitor 13:15 cron skipped, dispatched at 15:20.
- 2026-12-26: Issue #132 closed: 1 email-only late listing (Coca-Cola HBC Senior Cloud Engineer, New Cairo, 35h). Gap Monitor 21:15 cron skipped, dispatched at 00:20.
- 2026-12-26: Issue #133 closed: 2 email-only late listings (Thrive IT Endpoint Engineer Abu Dhabi, Sam Precious Metals IT Network Specialist Dubai; 21h). Probe warning only; scans collected LinkedIn jobs every hour.
- 2026-12-26: Issue #134 closed: 3 email-only late listings (26-33h) + 3 LinkedIn late listings first collected by the 13:35 scan (HiredBuddy Network Engineer 22h, Enterprise Data Architect 12h, Cairo IT Specialist 10h; Fast Lane running). Hourly check started the main scan at 12:57. Gap Monitor 12:15 cron skipped, dispatched at 15:20.
- 2026-12-27: Issue #135 closed: 1 email-only late listing (TAT IT Associate Dubai 29.5h) + 1 LinkedIn late listing (Six Sense IT Lead Specialist Dubai 22.7h; 5 scans + Fast Lane missed it, caught by the 14:48 scan). The hourly check started the main scan at 13:47. Gap Monitor 06:15/09:15/15:15 crons skipped, dispatched at 12:25 and 18:20.
- 2026-12-28: Issue #136 closed: 1 borderline (Crewlia IT Operations Engineer UAE, 1.0h, fast keyword `IT Engineer`, collected by the Fast Lane; short LinkedIn listing delay). Gap Monitor 22:15/03:15 crons skipped, dispatched at 00:20 and 06:20.
- 2026-12-28: Hourly stale-scan check started the main scan at 09:05 (6.5h old). Issue #137 closed: 2 email-only late listings (QIC InfoSec Officer Dubai 25.7h, Interact SysAdmin Cairo 21.5h) + 2 LinkedIn late listings caught by the 10:21 scan (Paramount InfoSec GRC Consultant Dubai 18.6h, 4 scans + Fast Lane missed; First Point Solution Architect Abu Dhabi 7h, 09:05 scan missed it).
- 2026-12-28: Hourly stale-scan check started the main scan again at 16:51. Issue #138 closed: 2 email-only late listings (Core42 Network & Security Architect Abu Dhabi 33h, Link Datacenter NIX Systems Engineer Cairo 27h; 7 scans + Fast Lane never saw them). Gap Monitor 14:15/18:15 crons skipped, dispatched at 15:20 and 21:20.
- 2026-12-29: Owner asked why job cards had no CV button: the "📋 [8/10] ..." cards come from `user_alerts.py` (per-user instant alerts for jobs the Fast Lane/enricher did not alert), which sent plain text. Fixed: those cards now carry the shared job buttons in the owner's chat only (other users stay plain, since the pack uses the owner's master CV); falls back to plain text if Telegram refuses the buttons. Test: `cloud/tests/test_user_alerts.py`.
- 2026-12-29: Owner: "when any job rate start from 6/10 to 10/10 create the files automatic, 5 or less don't" → `cloud/auto_drive.py` (Fast Lane sweep) starts drive-pack.yml for every new job scored >= 6, once; <= 5 stays button-only. ~20-45 such jobs/day, each pack uses Groq (CV tailoring + letter, 120b then 20b). Test: `cloud/tests/test_auto_drive.py`.
- 2026-12-29: Issue #139 closed: 3 email-only late listings (UAE IT titles, 17-30h) + 2 LinkedIn late listings (HiredBuddy DBA 23.5h; TalentOne Senior Resident Network Engineer Abu Dhabi 5h, fast keyword, Fast Lane running, caught by the 10:09 scan the hourly check started) + Accor Assistant IT Manager left alone. Gap Monitor 09:15 cron skipped, dispatched at 12:20.

- 2026-12-29: Issue #140: 2 of 4 findings (Lockheed SysAdmin 36h, Faze 3 Lead IT Infrastructure Engineer 28h) were alerted within seconds of posting on 12-28; an email copy on 12-29 rewrote their source + date_collected. Root cause fixed in `db.sync_jobs` (keep first-seen date/source) + gap monitor `detected_at` (tests `test_sync_jobs.py`, `test_gap_monitor.py`). Other 2: LinkedIn late listings (Innovo Technical Engineer 7h, Tech Fortress Network Support Engineer 5h; loose fast-keyword matches, Fast Lane running). Auto CV packs verified live: 3 fresh 6+ jobs built 18:26-19:50.
- 2026-12-30: Issue #141 closed: 1 LinkedIn late listing (AZD SCADA Engineer Muscat 12h, non-IT loose `IT Engineer` match; 17:41/19:01 scans + Fast Lane missed it, 00:24 scan caught it).
- 2026-12-30: Issue #142 closed: 2 Crewlia 1.0h borderlines (IT Manager Remote, left alone; IT Operations Engineer), collected by the Fast Lane and alerted within 9 s; LinkedIn listed them in search ~1h after posting (same pattern as #136). Gap Monitor 09:15 cron skipped, dispatched at 12:20.
- 2026-12-31: Issue #143 (AR Specialist 1.0h borderline) led to 2 Fast Lane fixes. (1) Loop bug from 2026-12-20 (`9c48083`): `wake` subtracted the scan time twice, so cycles ran back to back (~50 s instead of 90 s, 400+ cycles per run instead of 230) and LinkedIn now 429s ~72 of 78 queries per cycle (was ~40). Fixed with `fastlane.next_wake`. (2) Groq daily quota (both models) ran out at ~08:47 and again before 12:20, leaving 7 jobs unscored and unalerted (the scheduled enricher scores silently). The Fast Lane now retries unscored LinkedIn jobs from the last 6h every 10 min with `--alert` (`_retry_unscored`, max 10). Auto CV packs (18 today, 29 on 12-30) share that Groq quota: owner decision pending on a daily cap or a higher threshold. Tests: `test_fastlane_loop.py`.
- 2026-12-31: Fast Lane pacing fix verified (229 cycles in the 12:26 run) and the unscored retry alerted 5 missed jobs (12:38-13:42). Issue #144 closed: BENO IT Administrator Cairo 16h (4 scans missed). Root cause: LinkedIn 429s ~82% of main-scan and ~90% of Fast Lane searches since ~12-28, unchanged by the pacing fix. Owner action: add the `LINKEDIN_PROXY` repository secret.
- 2027-01-01: Issue #145 closed: ByteDance PhD AI Evaluation Engineer Intern Dubai 14h (non-target loose `System Engineer` match, score 1; 3 scans missed it). Same LinkedIn-429 cause as #144. Gap Monitor 00:15 cron skipped, dispatched at 03:21.
- 2027-01-01: Issue #146 closed: 1 manager title left alone (Xad IT Major Incident Manager Dubai 16h, late_pickup; 3 scans missed it, the 16:30 scan the hourly check started caught it; same LinkedIn-429 cause). Gap Monitor 09:15 cron skipped, dispatched at 12:21.
- 2027-01-02: Issue #147 closed: 2 Dubai late pickups at 24.0h (Xad Infrastructure & Cloud Ops Engineer score 9, Talentmate IT Network Specialist score 7; fast keywords, Fast Lane running, 5 scans missed, the 00:06 scan caught them) got NO alert and no CV pack because the posting time was 24h old (`setting_alert_max_age_hours` 24). Proposed to owner: raise it to 48. Plus a non-target Quantum ERP sales job (3h scan_gap, score 1). Gap Monitor 02:15 cron skipped, dispatched at 03:20.
- 2027-01-02: Owner asked (voice call, relayed) for LinkedIn post jobs with an Email button that drafts a Gmail email with a tailored CV; chose web search API, Apps Script drafts, reworded bullets with checks. Built (see LinkedIn posts section); waits on the `SERPER_API_KEY` secret and the Apps Script update. Tests: `test_linkedin_posts.py`.
- 2027-01-02: Owner asked (voice call, relayed) for an "improver" agent finding free ways to get jobs earlier (UAE, Middle East, Europe), approval before anything is added. Built the daily Improver (no AI tokens; live source tests + GitHub search; Telegram shortlist with approve buttons; approved ideas become `improver` issues). Tests: `test_improver.py`.
