"""Tests for cloud/improver.py (no network, no AI)."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import button_presses as bp  # noqa: E402
import improver as imp  # noqa: E402

NOW = datetime(2027, 1, 2, 6, 0, tzinfo=timezone.utc)


class Resp:
    def __init__(self, status=200, text="", data=None):
        self.status_code, self.text, self._data = status, text, data

    def json(self):
        return self._data


def test_catalog_is_valid_and_ids_unique():
    cat = imp.load_catalog()
    ids = [s["id"] for s in cat["sources"]]
    assert len(ids) == len(set(ids))
    for s in cat["sources"]:
        assert s["kind"] in ("api", "page", "key", "idea")
        assert s["kind"] in ("key", "idea") or s.get("probe", {}).get("url")
        assert "\u2014" not in json.dumps(s, ensure_ascii=False)


def test_measure_counts_jobs_and_it_jobs():
    body = json.dumps({"data": [{"title": "IT Support Engineer"}, {"title": "Chef"},
                                {"title": "DevOps Engineer"}], "meta": [1]})
    assert imp.measure(body, "list") == (3, 2)
    assert imp.measure("not json", "list") == (0, 0)
    boiler = json.dumps([{"title": "Chef", "descriptionHtml": "cloud security network"},
                         {"text": "Network Engineer", "description": "x"}])
    assert imp.measure(boiler, "list") == (2, 1)      # titles only, not boilerplate
    assert imp.measure('<a href="/jobs/p/1">Help Desk</a><a href="/jobs/p/2">x</a>', 'href="/jobs/p/')[0] == 2


def test_probe_statuses():
    src = {"probe": {"url": "https://x", "count": "list"}}
    ok = imp.probe(src, get=lambda *a, **k: Resp(200, json.dumps([{"t": "network engineer"}])))
    assert ok == {"status": "works", "jobs": 1, "it_jobs": 1}
    assert imp.probe(src, get=lambda *a, **k: Resp(429))["status"] == "blocked"
    assert imp.probe(src, get=lambda *a, **k: Resp(200, "[]"))["status"] == "empty"
    assert imp.probe({"kind": "idea"})["status"] == "untested"


def _repo(name, stars=500, lic="mit", days=5, lang="Python", desc="LinkedIn Indeed job scraper"):
    return {"full_name": name, "stargazers_count": stars, "license": {"spdx_id": lic},
            "pushed_at": (NOW - timedelta(days=days)).isoformat().replace("+00:00", "Z"),
            "language": lang, "description": desc, "html_url": f"https://github.com/{name}",
            "topics": []}


def test_repo_score_filters_licence_staleness_and_known_sources():
    already = ["bayt", "adzuna"]
    assert imp.repo_score(_repo("a/jobspy"), already, NOW) > 0
    assert imp.repo_score(_repo("a/gpl", lic="gpl-3.0"), already, NOW) == 0
    assert imp.repo_score(_repo("a/old", days=400), already, NOW) == 0
    assert imp.repo_score(_repo("a/bayt", desc="scraper"), already, NOW) == 0
    gulf = imp.repo_score(_repo("a/x", desc="Dubai UAE LinkedIn jobs"), already, NOW)
    plain = imp.repo_score(_repo("a/y", desc="LinkedIn jobs"), already, NOW)
    assert gulf > plain


def test_pick_skips_decided_and_recent_and_caps_kinds():
    ideas = [{"id": f"source:s{i}", "kind": "source", "score": 10 - i} for i in range(5)] + \
            [{"id": f"repo:r{i}", "kind": "repo", "score": 3} for i in range(3)]
    state = {imp.key_of("source:s0"): {"status": "skipped"},
             imp.key_of("source:s1"): {"status": "shown", "shown_at": (NOW - timedelta(days=2)).isoformat()},
             imp.key_of("source:s2"): {"status": "shown", "shown_at": (NOW - timedelta(days=20)).isoformat()}}
    chosen = [i["id"] for i in imp.pick(ideas, state, NOW, limit=5, per_kind=3)]
    assert chosen == ["source:s2", "source:s3", "source:s4", "repo:r0", "repo:r1"]


def test_message_buttons_and_no_dashes():
    ideas = [{"id": "source:a", "kind": "source", "name": "A \u2014 jobs", "region": "UAE",
              "cost": "free", "check": "tested today: 5 jobs, 2 IT", "how": "do x", "url": "https://a"}]
    text, markup = imp.format_message(ideas, {"LinkedIn": 40, "Bayt": 3}, approved_waiting=1)
    assert "\u2014" not in text and "\u2013" not in text
    assert "LinkedIn 40, Bayt 3" in text and "waiting to be built: 1" in text
    datas = [b["callback_data"] for row in markup["inline_keyboard"] for b in row]
    assert datas == [imp.PREFIX_OK + imp.key_of("source:a"), imp.PREFIX_NO + imp.key_of("source:a")]
    assert all(len(d.encode()) <= 64 for d in datas)
    assert imp.format_message([], {})[1] is None


def test_decide_and_issue_opening():
    state = imp.remember({}, [{"id": "repo:a/b", "kind": "repo", "name": "a/b", "url": "u", "how": "h",
                               "region": "", "cost": "free", "check": "c"}], NOW)
    k = imp.key_of("repo:a/b")
    reply, changed = imp.decide(state, imp.PREFIX_OK + k)
    assert changed and "Approved" in reply and state[k]["status"] == "approved"
    assert imp.decide(state, imp.PREFIX_OK + k) == ("", False)          # same press twice
    posts = []

    def post(url, **kw):
        posts.append(kw["json"])
        return Resp(201, data={"number": 150})
    assert imp.open_issues(state, "gh", "o/r", post=post) == 1
    assert state[k]["issue"] == 150 and posts[0]["labels"] == ["improver"]
    assert imp.open_issues(state, "gh", "o/r", post=post) == 0          # never twice
    reply, changed = imp.decide(state, imp.PREFIX_NO + "unknown")
    assert not changed


def test_button_presses_route_improver_presses_once():
    store = {}
    cbs = [{"callback_query_id": "c1", "data": "impok_abc", "chat_id": 1},
           {"callback_query_id": "c2", "data": "drive_1", "chat_id": 1}]
    with mock.patch.object(bp.db, "get_config", side_effect=lambda u, k, key, d="": store.get(key, d)), \
         mock.patch.object(bp.db, "set_config", side_effect=lambda u, k, key, v: store.update({key: v})), \
         mock.patch.object(imp, "handle_press") as hp:
        assert bp.handle_improver("u", "k", "t", cbs) == 1
        assert bp.handle_improver("u", "k", "t", cbs) == 0
    assert hp.call_count == 1 and hp.call_args.args[3]["data"] == "impok_abc"
