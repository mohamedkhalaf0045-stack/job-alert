"""Tests for the LinkedIn posts feature (no network): post parsing, the Email
button, email-mode dispatch, guarded bullet rewording and the email text."""
import json
import os
import sys
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import button_presses as bp  # noqa: E402
import cv_builder  # noqa: E402
import drive_pack  # noqa: E402
import linkedin_posts as lp  # noqa: E402
import telegram_notify as tg  # noqa: E402

PID = "7281234567890123456"
URL = f"https://www.linkedin.com/posts/acme_hiring-itsupport-activity-{PID}-AbCd"


def test_contact_email_skips_junk_and_own_address():
    text = "Logo logo@2x.png. Send CV to Careers@Acme.ae. Me: me@mail.com"
    assert lp.contact_email(text) == "careers@acme.ae"
    assert lp.contact_email("mail noreply@acme.com or hr@acme.com") == "hr@acme.com"
    assert lp.contact_email("only me@mail.com", ignore={"me@mail.com"}) == ""
    assert lp.contact_email("no address here") == ""


def test_activity_id_and_posted_time():
    assert lp.activity_id(URL) == PID
    assert lp.activity_id("https://www.linkedin.com/feed/update/urn:li:activity:7281234567890123456/") == PID
    assert lp.activity_id("https://www.linkedin.com/jobs/view/4507907133") == ""
    when = lp.posted_at(PID)
    assert when and when.year == 2025            # the id encodes the posting time
    assert lp.posted_at("abc") is None


def test_build_queries_groups_keywords_and_respects_budget():
    kws = [f"K{i}" for i in range(12)]
    qs = lp.build_queries(kws, max_queries=2, per_query=5)
    assert len(qs) == 2
    assert qs[0].startswith("site:linkedin.com/posts")
    assert '"K0" OR "K1" OR "K2" OR "K3" OR "K4"' in qs[0] and '"K5"' in qs[1]
    assert "Dubai" in qs[0] and "hiring" in qs[0]


def test_post_text_from_json_ld():
    page = ('<script type="application/ld+json">' + json.dumps(
        {"@type": "SocialMediaPosting", "articleBody": "We are hiring an IT Support Engineer in Dubai",
         "author": {"name": "Acme HR"}}) + "</script>")
    assert lp.post_text_from_html(page) == ("We are hiring an IT Support Engineer in Dubai", "Acme HR")
    og = '<meta property="og:description" content="Hiring: Help Desk &amp; more">'
    assert lp.post_text_from_html(og) == ("Hiring: Help Desk & more", "")


def test_candidates_filters_hiring_keyword_country_and_age():
    now = lp.posted_at(PID).replace(hour=lp.posted_at(PID).hour)
    old_pid = str(int(PID) - (72 * 3600 * 1000 << 22))          # 72h earlier
    results = [
        {"link": URL + "?trk=x", "title": "t", "snippet": ""},
        {"link": URL, "title": "dup"},                           # same post twice
        {"link": f"https://www.linkedin.com/posts/b-activity-{old_pid}-x"},
        {"link": "https://www.linkedin.com/posts/c-activity-7281234567890123999-x"},
    ]
    texts = {
        lp.canonical_post_url(URL): ("We are hiring an IT Support engineer in Dubai. CV to hr@acme.ae", "Acme"),
        "https://www.linkedin.com/posts/c-activity-7281234567890123999-x": ("Hiring IT Support in London", ""),
    }
    out = lp.candidates(results, ["IT Support"], now, fetch=lambda u: texts.get(u, ("", "")))
    assert [p["id"] for p in out] == [PID]
    assert out[0]["keyword"] == "IT Support" and out[0]["author"] == "Acme"


def test_to_job_without_groq_uses_keyword_and_author():
    post = {"id": PID, "url": URL, "text": "Hiring IT Support in Dubai", "author": "Acme",
            "keyword": "IT Support", "posted": datetime(2026, 1, 1, 8, tzinfo=timezone.utc)}
    job = lp.to_job(post, groq_key="")
    assert job["Id"] == f"post_{PID}" and job["Title"] == "IT Support"
    assert job["Company"] == "Acme" and job["Location"] == "UAE"
    assert job["PostedDate"] == "2026-01-01T08:00:00Z"
    with mock.patch.object(lp, "extract_job", return_value={"is_job_post": False}):
        assert lp.to_job(post, groq_key="x") is None


def test_email_button_only_on_post_cards_with_an_address():
    rows = tg.job_keyboard(f"post_{PID}", email=True)["inline_keyboard"]
    assert any(b["callback_data"] == f"email_post_{PID}" for row in rows for b in row)
    assert len(f"email_post_{PID}".encode()) <= 64
    assert tg._post_has_email({"description": "cv to hr@acme.ae"}, f"post_{PID}")
    assert not tg._post_has_email({"description": "cv to hr@acme.ae"}, "4507907133")
    assert not tg._post_has_email({"description": "apply on the site"}, f"post_{PID}")
    normal = tg.job_keyboard("4507907133")["inline_keyboard"]
    assert not any(b["callback_data"].startswith("email_") for row in normal for b in row)


def test_email_press_dispatches_email_mode_and_is_not_marked_built():
    assert bp.job_id_of(f"email_post_{PID}") == f"post_{PID}"
    assert bp.mode_of(f"email_post_{PID}") == "email" and bp.mode_of("drive_1") == "pack"
    with mock.patch.object(bp.requests, "post") as post:
        post.return_value.status_code = 204
        assert bp.start_drive_pack(f"post_{PID}", "gh", repo="o/r", mode="email")
        assert post.call_args.kwargs["json"]["inputs"] == {"job_id": f"post_{PID}", "mode": "email"}
        assert bp.start_drive_pack("111", "gh", repo="o/r")
        assert post.call_args.kwargs["json"]["inputs"] == {"job_id": "111"}   # unchanged
    store = {}
    updates = [{"update_id": 1, "callback_query": {
        "id": "cbE", "data": f"email_post_{PID}", "message": {"chat": {"id": 42}}}}]
    with mock.patch.object(bp.tg, "get_updates", return_value=updates), \
         mock.patch.object(bp.db, "get_config", side_effect=lambda u, k, key, d="": store.get(key, d)), \
         mock.patch.object(bp.db, "set_config", side_effect=lambda u, k, key, v: store.update({key: v})), \
         mock.patch.object(bp, "start_drive_pack", return_value=True) as start, \
         mock.patch.object(bp, "respond") as respond:
        assert bp.handle_presses("u", "k", "t", "gh") == 1
    assert start.call_args.kwargs["mode"] == "email"
    assert respond.call_args.args[-1] == "email"
    assert "drive_auto_built" not in store


MASTER = {
    "name": "Sam Example", "headline": "IT Support Engineer", "summary": "Supports users.",
    "contact": ["Dubai, UAE", "+971 50 000 0000", "sam@example.net"],
    "skills": [{"category": "Cloud", "items": ["Microsoft 365", "Intune"]}],
    "experience": [{"title": "IT Support", "company": "Acme", "dates": "2020 - 2024",
                    "bullets": ["Managed Microsoft 365 and Intune for 250 users",
                                "Fixed printers"]}],
    "education": [{"degree": "BSc", "school": "Uni"}],
    "certifications": ["AZ-900"],
}


def test_reword_keeps_core_and_rejects_invented_facts():
    plan = {"bullet_order": {"0": [1, 0]},
            "bullet_rewrites": {"0": {"0": "Administered Microsoft 365 \u2014 Intune for 250 users",
                                      "1": "Fixed printers and AWS servers for 900 users"}}}
    cv = cv_builder.apply_tailoring(MASTER, plan, reword=True)
    bullets = cv["experience"][0]["bullets"]
    assert bullets == ["Fixed printers", "Administered Microsoft 365, Intune for 250 users"]
    for key in ("contact", "education", "certifications"):
        assert cv[key] == MASTER[key]
    assert cv["experience"][0]["company"] == "Acme" and cv["experience"][0]["dates"] == "2020 - 2024"
    # without reword the rewrites are ignored (the Drive pack keeps its behaviour)
    plain = cv_builder.apply_tailoring(MASTER, plan)
    assert plain["experience"][0]["bullets"] == ["Fixed printers",
                                                 "Managed Microsoft 365 and Intune for 250 users"]
    assert "bullet_rewrites" in cv_builder.build_tailor_prompt(MASTER, {}, "", reword=True)
    assert "bullet_rewrites" not in cv_builder.build_tailor_prompt(MASTER, {}, "")


def test_email_text_has_no_dashes_and_no_hyphen_in_file_name():
    text = drive_pack.compose_email(MASTER, "I fit the role \u2014 see my CV \u2013 thanks.")
    assert "\u2014" not in text and "\u2013" not in text
    assert text.startswith("Dear Hiring Team,") and "Sam Example" in text
    assert drive_pack.email_subject({"title": "IT Support \u2014 Dubai"}) == "Application for IT Support, Dubai"
    assert "-" not in cv_builder.file_name(MASTER)


def test_test_card_is_marked_and_shows_email_button():
    text, markup = lp.test_card()
    assert text.startswith("\U0001f9ea TEST CARD")
    datas = [b["callback_data"] for row in markup["inline_keyboard"] for b in row]
    assert f"email_{lp.TEST_JOB_ID}" in datas and f"drive_{lp.TEST_JOB_ID}" in datas
