"""Tests for cloud/drive_pack.py and the shared Telegram job keyboard (no network)."""
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import drive_pack as dp  # noqa: E402
import telegram_notify as tg  # noqa: E402

MASTER = {
    "name": "Sam Example",
    "headline": "IT Systems Administrator",
    "contact": ["Abu Dhabi, UAE", "+971 50 000 0000"],
    "summary": "Admin with 8+ years supporting 500+ users.",
    "skills": [{"category": "Cloud", "items": ["M365", "Intune"]}],
    "experience": [{"title": "Admin", "company": "A", "dates": "2022 - 2026",
                    "bullets": ["Managed Intune for 500 devices"]}],
    "certifications": ["AZ-900"],
}
JOB = {"title": "IT Support Engineer / L2", "company": "Acme: Corp",
       "location": "Dubai", "description": "Support 300 users. 3 years experience.",
       "url": "https://www.linkedin.com/jobs/view/123"}

BODY = ("I am applying for the IT Support Engineer role at Acme. " * 4 + "\n\n" +
        "In my 8 years as an administrator I managed Intune for 500 devices. " * 3 + "\n\n" +
        "I would welcome an interview to discuss how I can support your 300 users.")


def test_folder_name_is_drive_safe():
    name = dp.folder_name(JOB, today="2026-12-20")
    assert name == "Acme Corp - IT Support Engineer L2 (2026-12-20)"
    assert "/" not in name and ":" not in name


def test_folder_name_defaults():
    assert dp.folder_name({}, today="2026-12-20") == "Company - Job (2026-12-20)"


def test_clean_letter_strips_greeting_signoff_and_markdown():
    raw = "Here is your cover letter:\n\nDear Hiring Manager,\n\n**Hello** body.\n\nSincerely,\nSam"
    assert dp.clean_letter(raw) == "Hello body."


def test_letter_safety_allows_numbers_from_cv_or_job():
    assert dp.letter_is_safe(BODY, MASTER, JOB)


def test_letter_safety_rejects_invented_numbers():
    assert not dp.letter_is_safe(BODY + " I cut costs by 47%.", MASTER, JOB)


def test_letter_safety_rejects_placeholders_and_short_text():
    assert not dp.letter_is_safe(BODY + " [Company Name]", MASTER, JOB)
    assert not dp.letter_is_safe("Too short.", MASTER, JOB)


def test_write_letter_retries_then_gives_up_without_key():
    assert dp.write_letter_body(MASTER, JOB, "") == ""


def test_write_letter_uses_first_safe_answer():
    bad = {"choices": [{"message": {"content": BODY + " Saved 99 hours."}}]}
    good = {"choices": [{"message": {"content": BODY}}]}
    responses = [mock.Mock(status_code=200, json=mock.Mock(return_value=bad)),
                 mock.Mock(status_code=200, json=mock.Mock(return_value=good))]
    with mock.patch.object(dp.requests, "post", side_effect=responses) as post:
        assert dp.write_letter_body(MASTER, JOB, "key", models=("m",)) == BODY
    assert post.call_count == 2


def test_write_letter_waits_after_rate_limit():
    limited = mock.Mock(status_code=429, headers={"retry-after": "12"})
    good = mock.Mock(status_code=200, json=mock.Mock(
        return_value={"choices": [{"message": {"content": BODY}}]}))
    waits = []
    with mock.patch.object(dp.requests, "post", side_effect=[limited, good]):
        assert dp.write_letter_body(MASTER, JOB, "key", sleep=waits.append, models=("m",)) == BODY
    assert waits == [13.0]


def test_write_letter_falls_back_to_next_model_on_daily_limit():
    limited = mock.Mock(status_code=429, headers={"retry-after": "3600"})
    good = mock.Mock(status_code=200, json=mock.Mock(
        return_value={"choices": [{"message": {"content": BODY}}]}))
    with mock.patch.object(dp.requests, "post", side_effect=[limited, good]) as post:
        assert dp.write_letter_body(MASTER, JOB, "key", sleep=lambda s: None,
                                    models=("big", "small")) == BODY
    assert [c.kwargs["json"]["model"] for c in post.call_args_list] == ["big", "small"]


def test_write_letter_gives_up_when_every_model_is_out_of_quota():
    limited = mock.Mock(status_code=429, headers={"retry-after": "3600"})
    with mock.patch.object(dp.requests, "post", return_value=limited) as post:
        assert dp.write_letter_body(MASTER, JOB, "key", sleep=lambda s: None,
                                    models=("big", "small")) == ""
    assert post.call_count == 2


def test_compose_letter_has_header_and_signoff():
    text = dp.compose_letter(MASTER, JOB, "Body.", today="20 December 2026")
    assert text.startswith("Sam Example\nAbu Dhabi, UAE | +971 50 000 0000")
    assert "Dear Hiring Manager," in text and "Re: IT Support Engineer / L2" in text
    assert text.rstrip().endswith("Sincerely,\nSam Example")


def test_keyboard_has_drive_button():
    kb = tg.job_keyboard("4503043718")
    datas = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
    assert "drive_4503043718" in datas
    # one on-demand creation button; the old pre-generated draft buttons are gone
    assert not any(d.startswith(("cover_", "cv_")) for d in datas)
    assert all(len(d.encode()) <= 64 for d in datas)


def test_keyboard_skipped_for_ids_too_long_for_telegram():
    assert tg.job_keyboard("a" * 64) is None      # sha256 ids from non-LinkedIn sources
    assert tg.job_keyboard("") is None


def test_score_alert_attaches_keyboard():
    with mock.patch.object(tg, "send_message", return_value=True) as send:
        tg.send_score_alert("t", "c", {"title": "X"}, {"overall_score": 7}, job_id="123")
    assert send.call_args.kwargs["reply_markup"]["inline_keyboard"]


def test_letter_problem_names_the_reason():
    assert dp.letter_problem(BODY, MASTER, JOB) == ""
    assert dp.letter_problem("short", MASTER, JOB).startswith("too short")
    assert dp.letter_problem(BODY + " I cut costs by 47%.", MASTER, JOB) == \
        "numbers not in CV or job post: 47"


def test_cv_tailor_falls_back_to_small_model():
    import cv_builder
    limited = mock.Mock(status_code=429)
    good = mock.Mock(status_code=200, json=mock.Mock(return_value={
        "choices": [{"message": {"content": '{"cert_order": [0]}'}}]}))
    with mock.patch("requests.post", side_effect=[limited, good]) as post:
        cv, tailored = cv_builder.tailor(MASTER, JOB, "desc", "key")
    assert tailored and cv["certifications"] == ["AZ-900"]
    assert [c.kwargs["json"]["model"] for c in post.call_args_list] == list(cv_builder.TAILOR_MODELS)


def test_cv_tailor_waits_on_short_rate_limit():
    import cv_builder
    limited = mock.Mock(status_code=429, headers={"retry-after": "9"})
    good = mock.Mock(status_code=200, json=mock.Mock(return_value={
        "choices": [{"message": {"content": '{"cert_order": [0]}'}}]}))
    waits = []
    with mock.patch("requests.post", side_effect=[limited, good]) as post:
        _, tailored = cv_builder.tailor(MASTER, JOB, "desc", "key", sleep=waits.append)
    assert tailored and waits == [10.0]
    assert post.call_args_list[1].kwargs["json"]["model"] == cv_builder.TAILOR_MODELS[0]


def test_parse_plan_repairs_small_model_json():
    import cv_builder
    text = '```json\n{"skill_items": {0: [1, 0],}, "cert_order": [0,],}\n```'
    assert cv_builder.parse_plan(text) == {"skill_items": {"0": [1, 0]}, "cert_order": [0]}
    assert cv_builder.parse_plan("no plan here") is None
