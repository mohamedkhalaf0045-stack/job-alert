"""Tests for cloud/button_presses.py (polling-mode button handling, no network)."""
import json
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import button_presses as bp  # noqa: E402


def _update(uid, cb_id, data):
    return {"update_id": uid, "callback_query": {
        "id": cb_id, "data": data, "message": {"chat": {"id": 42}}}}


def test_job_id_of():
    assert bp.job_id_of("drive_4504502579") == "4504502579"
    assert bp.job_id_of("cover_123") == "123"      # old cards build on demand too
    assert bp.job_id_of("good_123") == ""
    assert bp.job_id_of("drive_../../x") == ""


def test_handles_new_press_once_and_only_peeks():
    store = {}
    updates = [_update(1, "cbA", "drive_111"), _update(2, "cbB", "good_111"),
               _update(3, "cbC", "cv_222")]
    with mock.patch.object(bp.tg, "get_updates", return_value=updates) as get, \
         mock.patch.object(bp.db, "get_config", side_effect=lambda u, k, key, d="": store.get(key, d)), \
         mock.patch.object(bp.db, "set_config", side_effect=lambda u, k, key, v: store.update({key: v})), \
         mock.patch.object(bp, "start_drive_pack", return_value=True) as start, \
         mock.patch.object(bp, "respond") as respond:
        assert bp.handle_presses("u", "k", "t", "gh") == 2
        assert bp.handle_presses("u", "k", "t", "gh") == 0     # second peek: nothing new
    assert get.call_args.kwargs["offset"] == 0                  # never confirms updates
    assert [c.args[0] for c in start.call_args_list] == ["111", "222"]
    assert json.loads(store[bp.HANDLED_KEY]) == ["cbA", "cbC"]
    assert json.loads(store["drive_auto_built"]) == ["111", "222"]   # auto path skips them
    assert respond.call_count == 2


def test_no_presses_means_no_db_calls():
    with mock.patch.object(bp.tg, "get_updates", return_value=[]), \
         mock.patch.object(bp.db, "get_config") as get_config:
        assert bp.handle_presses("u", "k", "t", "gh") == 0
    get_config.assert_not_called()


def test_missing_token_does_nothing():
    with mock.patch.object(bp.tg, "get_updates") as get:
        assert bp.handle_presses("u", "k", "t", "") == 0
    get.assert_not_called()
