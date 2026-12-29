import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from auto_drive import pick_jobs  # noqa: E402

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
SINCE = NOW - timedelta(hours=2)


def row(jid, score, collected_h_ago=0.5, posted_h_ago=1.0):
    return {"job_id": jid, "llm_score": score,
            "date_collected": (NOW - timedelta(hours=collected_h_ago)).isoformat(),
            "date_posted": (NOW - timedelta(hours=posted_h_ago)).isoformat()
            if posted_h_ago is not None else None}


def pick(rows, built=(), limit=3):
    return pick_jobs(rows, set(built), SINCE, 6, 24, NOW, limit=limit)


def test_six_and_above_are_built_five_is_not():
    rows = [row("a", 6), row("b", 10), row("c", 5), row("d", 0)]
    assert sorted(pick(rows)) == ["a", "b"]


def test_never_twice():
    assert pick([row("a", 8)], built=["a"]) == []


def test_jobs_before_feature_start_skipped():
    assert pick([row("old", 9, collected_h_ago=3)]) == []


def test_stale_posting_skipped_unknown_date_allowed():
    rows = [row("stale", 9, posted_h_ago=30), row("nodate", 9, posted_h_ago=None)]
    assert pick(rows) == ["nodate"]


def test_per_sweep_limit_oldest_first():
    rows = [row(str(i), 7, collected_h_ago=1 - i / 10) for i in range(5)]
    assert pick(rows, limit=3) == ["0", "1", "2"]
