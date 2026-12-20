"""Tests for cloud/cv_builder.py tailoring rules (no network, no browser)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import cv_builder as cb  # noqa: E402

MASTER = {
    "name": "Sam Example",
    "headline": "IT Systems Administrator | Microsoft 365",
    "contact": ["Abu Dhabi, UAE", "+971 50 000 0000"],
    "summary": "Admin with 8+ years supporting 500+ users at 99.9% uptime.",
    "skills": [{"category": "Cloud", "items": ["M365", "Intune", "Entra ID"]},
               {"category": "Network", "items": ["FortiGate", "VLAN"]}],
    "experience": [{"title": "Admin", "company": "A", "dates": "2022 – 2026",
                    "bullets": ["did AD", "did Intune", "did backups"]}],
    "certifications": ["AZ-900", "CCNA"],
}


def test_reorders_without_dropping_or_adding():
    plan = {"skill_order": [1, 7, "x", 1], "skill_items": {"0": [2, 0]},
            "bullet_order": {"0": [1]}, "cert_order": [1]}
    cv = cb.apply_tailoring(MASTER, plan)
    assert [g["category"] for g in cv["skills"]] == ["Network", "Cloud"]
    assert cv["skills"][1]["items"] == ["Entra ID", "M365", "Intune"]
    assert cv["experience"][0]["bullets"] == ["did Intune", "did AD", "did backups"]
    assert cv["certifications"] == ["CCNA", "AZ-900"]
    assert MASTER["skills"][0]["items"] == ["M365", "Intune", "Entra ID"]  # master untouched


def test_rejects_invented_numbers_in_summary_and_headline():
    ok = cb.apply_tailoring(MASTER, {"summary": "Intune-focused admin, 8+ years, 500+ users."})
    assert ok["summary"].startswith("Intune-focused")
    bad = cb.apply_tailoring(MASTER, {"summary": "Admin with 12 years and 2000 users.",
                                      "headline": "Senior Admin | 15 years"})
    assert bad["summary"] == MASTER["summary"]
    assert bad["headline"] == MASTER["headline"]


def test_empty_plan_keeps_master():
    cv = cb.apply_tailoring(MASTER, {})
    assert cv["summary"] == MASTER["summary"] and cv["skills"] == MASTER["skills"]


def test_tailor_without_key_returns_master():
    cv, tailored = cb.tailor(MASTER, {"job_title": "x"}, "desc", "")
    assert not tailored and cv == MASTER


def test_render_html_escapes_and_has_sections():
    cv = dict(MASTER, summary="R&D <b>")
    out = cb.render_html(cv)
    assert "R&amp;D &lt;b&gt;" in out
    for section in ["Professional Summary", "Core Technical Skills", "Professional Experience"]:
        assert section in out


def test_file_name():
    # no job title / company in the name (owner rule)
    assert cb.file_name(MASTER, {"company": "YAS Projects LLC"}) == "Sam Example Resume.pdf"
    assert cb.file_name({"name": "SAM  EXAMPLE middle"}) == "Sam Example Resume.pdf"


LOCAL_MASTER = dict(MASTER, contact_extra="UAE Residence", contact_by_country={
    "Egypt": {"contact": ["Cairo, Egypt", "+20 100 000 0000"], "contact_extra": "",
              "phone": "+20 100 000 0000", "city": "Cairo"}})


def test_country_of():
    assert cb.country_of("New Cairo, Cairo, Egypt") == "Egypt"
    assert cb.country_of("Giza") == "Egypt"
    assert cb.country_of("Dubai, United Arab Emirates") == "UAE"
    assert cb.country_of("Remote") == ""


def test_localize_uses_egypt_contact_for_egypt_jobs():
    cv = cb.localize(LOCAL_MASTER, "Cairo, Egypt")
    assert cv["contact"] == ["Cairo, Egypt", "+20 100 000 0000"]
    assert cv["contact_extra"] == ""
    assert "contact_by_country" not in cv


def test_localize_keeps_default_contact_elsewhere():
    cv = cb.localize(LOCAL_MASTER, "Abu Dhabi, United Arab Emirates")
    assert cv["contact"] == MASTER["contact"] and cv["contact_extra"] == "UAE Residence"
    assert cb.localize(MASTER, "Cairo, Egypt")["contact"] == MASTER["contact"]  # no Egypt block


def test_local_contact_for_easy_apply():
    assert cb.local_contact(LOCAL_MASTER, "Alexandria, Egypt")["phone"] == "+20 100 000 0000"
    assert cb.local_contact(LOCAL_MASTER, "Dubai") == {}
