"""Groq scoring falls back to the smaller model when the main quota is gone."""
import json
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import enricher  # noqa: E402

ANSWER = json.dumps({"skills_match": 7, "experience_match": 6, "location_match": 9,
                     "seniority_match": 6, "overall_score": 7, "matched_skills": ["M365"],
                     "missing_skills": [], "red_flags": [], "reasoning": "fits"})


def _resp(status, content="", retry_after=None):
    r = mock.Mock(status_code=status, text="", headers={})
    if retry_after is not None:
        r.headers = {"retry-after": str(retry_after)}
    r.json.return_value = {"choices": [{"message": {"content": content}}]}
    r.raise_for_status = mock.Mock()
    return r


def test_daily_quota_falls_back_to_small_model():
    calls = [_resp(429, retry_after=1170), _resp(200, ANSWER + "\n")]
    with mock.patch.object(enricher.requests, "post", side_effect=calls) as post:
        score, reason, breakdown = enricher.cloud_score("prompt", "key")
    assert score == 7 and reason == "fits"
    models = [c.kwargs["json"]["model"] for c in post.call_args_list]
    assert models == [enricher.DEFAULT_CLOUD_MODEL, enricher.FALLBACK_CLOUD_MODEL]
    assert "response_format" not in post.call_args_list[1].kwargs["json"]


def test_both_models_out_of_quota_leaves_job_unscored():
    with mock.patch.object(enricher.requests, "post",
                           return_value=_resp(429, retry_after=1170)) as post:
        assert enricher.cloud_score("prompt", "key")[0] == -1
    assert post.call_count == 2


def test_breakdown_tolerates_trailing_commas():
    assert enricher._breakdown_from_json('{"overall_score": 6, "reasoning": "ok",}')["overall_score"] == 6
