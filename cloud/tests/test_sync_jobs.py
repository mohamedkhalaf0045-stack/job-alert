"""sync_jobs keeps a job's first-seen date_collected and source (issue #140)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import db  # noqa: E402

URL = "https://www.linkedin.com/jobs/view/4504767288"


class _Q:
    def __init__(self, store, op=None, data=None):
        self.store, self.op, self.data = store, op, data

    def select(self, *_a):
        return _Q(self.store, "select")

    def in_(self, *_a):
        return self

    def update(self, data):
        return _Q(self.store, "update", data)

    def insert(self, data):
        return _Q(self.store, "insert", data)

    def eq(self, *_a):
        return self

    def execute(self):
        if self.op in ("update", "insert"):
            self.store.setdefault(self.op, []).append(self.data)
        return type("R", (), {"data": self.store["rows"] if self.op == "select" else []})()


class _Client:
    def __init__(self, store):
        self.store = store

    def table(self, _name):
        return _Q(self.store)


def _sync(monkeypatch, existing, job, source):
    store = {"rows": existing}
    monkeypatch.setattr(db, "_get_client", lambda *_a: _Client(store))
    return db.sync_jobs("u", "k", [job], source=source), store


JOB = {"Id": "4504767288", "Title": "Systems Administrator", "Company": "Lockheed Martin",
       "Location": "Abu Dhabi", "Url": URL}
ROW = {"job_id": "4504767288", "url": URL, "title": "Systems Administrator",
       "company": "Lockheed Martin", "location": "Abu Dhabi", "source": "LinkedIn"}


def test_email_copy_of_known_job_changes_nothing(monkeypatch):
    summary, store = _sync(monkeypatch, [dict(ROW)], JOB, "Gmail/LinkedIn")
    assert summary["seen"] == 1 and summary["updated"] == 0
    assert "update" not in store


def test_changed_title_updates_text_but_keeps_date_and_source(monkeypatch):
    summary, store = _sync(monkeypatch, [dict(ROW, title="Sys Admin")], JOB, "Gmail/LinkedIn")
    assert summary["updated"] == 1
    upd = store["update"][0]
    assert upd["title"] == "Systems Administrator"
    assert "date_collected" not in upd and "source" not in upd


def test_new_job_is_inserted_with_its_source(monkeypatch):
    summary, store = _sync(monkeypatch, [], JOB, "Gmail/LinkedIn")
    assert summary["inserted"] == 1
    assert store["insert"][0]["source"] == "Gmail/LinkedIn"
