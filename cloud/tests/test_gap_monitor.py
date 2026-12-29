import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gap_monitor import _merge_handled, _suggest_keyword  # noqa: E402


def test_current_findings_always_kept_even_if_old():
    handled = {str(4480000000 + i) for i in range(600)}
    old_current = {"4470659508"}
    out = _merge_handled(handled, old_current, cap=500)
    assert "4470659508" in out
    assert len(out) == 500


def test_newest_old_ids_kept_and_order_numeric():
    handled = {"999", "1000", "4470659508"}
    out = _merge_handled(handled, set(), cap=2)
    assert out == ["1000", "4470659508"]


def test_under_cap_keeps_everything():
    out = _merge_handled({"1", "2"}, {"3"}, cap=10)
    assert out == ["1", "2", "3"]


def test_suggest_keyword_rejects_phrase_cut_at_connector():
    # Issue #90: produced the keyword "and Process Coordinator".
    assert _suggest_keyword("IT Operations and Process Coordinator") == ""
    assert _suggest_keyword("Head of IT Support") == ""


def test_suggest_keyword_still_builds_role_phrases():
    assert _suggest_keyword("Senior IT Support Engineer - L2") == "IT Support"
    assert _suggest_keyword("Information Technology Technician") == "Information Technology Technician"
    assert _suggest_keyword("IT Manager") == ""


def test_detected_at_uses_earlier_alert_time():
    from gap_monitor import detected_at
    r = {"date_collected": "2026-12-29T17:54:47+00:00",
         "telegram_sent_at": "2026-12-28T05:53:55+00:00"}
    assert detected_at(r).isoformat() == "2026-12-28T05:53:55+00:00"
    r2 = {"date_collected": "2026-12-29T10:00:00+00:00", "telegram_sent_at": None}
    assert detected_at(r2).isoformat() == "2026-12-29T10:00:00+00:00"
