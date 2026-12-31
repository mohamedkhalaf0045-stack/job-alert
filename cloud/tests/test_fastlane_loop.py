import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastlane import next_wake  # noqa: E402


def test_cycle_starts_loop_seconds_after_previous_start():
    # scan took 45 s: the next cycle starts at 90 s, not right after the scan
    assert next_wake(started=0, now=45, loop=90, deadline=10_000) == 90


def test_slow_scan_still_waits_a_little():
    assert next_wake(started=0, now=120, loop=90, deadline=10_000) == 125


def test_never_past_deadline():
    assert next_wake(started=0, now=45, loop=90, deadline=60) == 60
    assert next_wake(started=0, now=70, loop=90, deadline=60) == 70


def test_unscored_recent_picks_linkedin_rows_without_score():
    from fastlane import unscored_recent
    rows = [{"job_id": "1", "source": "LinkedIn", "llm_score": None},
            {"job_id": "2", "source": "LinkedIn", "llm_score": 7},
            {"job_id": "3", "source": "Bayt", "llm_score": None},
            {"job_id": "4", "source": "Gmail/LinkedIn", "llm_score": None}]
    assert unscored_recent(rows) == ["1", "4"]
    assert unscored_recent(rows, limit=1) == ["1"]


def test_retry_runs_at_most_every_ten_minutes(monkeypatch):
    import fastlane
    calls = []
    monkeypatch.setattr(fastlane, "_cfg", lambda *a: "")   # no DB: returns before querying
    monkeypatch.setattr(fastlane, "_last_retry", 0.0)
    fastlane._retry_unscored(now=1000.0)
    first = fastlane._last_retry
    fastlane._retry_unscored(now=1100.0)
    assert first == 1000.0 and fastlane._last_retry == 1000.0
    fastlane._retry_unscored(now=1700.0)
    assert fastlane._last_retry == 1700.0
