import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import user_alerts  # noqa: E402


def _capture(monkeypatch, fail_with_buttons=False):
    calls = []

    def fake_send(token, chat, text, reply_markup=None):
        calls.append(reply_markup)
        return not (fail_with_buttons and reply_markup)

    monkeypatch.setattr(user_alerts.telegram_notify, "send_message", fake_send)
    return calls


def test_owner_card_gets_cv_button(monkeypatch):
    calls = _capture(monkeypatch)
    assert user_alerts._send_single("t", "1", "msg", "4506664905", is_owner=True)
    buttons = [b["callback_data"] for row in calls[0]["inline_keyboard"] for b in row]
    assert "drive_4506664905" in buttons


def test_other_users_get_plain_text(monkeypatch):
    calls = _capture(monkeypatch)
    assert user_alerts._send_single("t", "2", "msg", "4506664905", is_owner=False)
    assert calls == [None]


def test_falls_back_to_plain_text_when_buttons_rejected(monkeypatch):
    calls = _capture(monkeypatch, fail_with_buttons=True)
    assert user_alerts._send_single("t", "1", "msg", "4506664905", is_owner=True)
    assert calls[0] is not None and calls[1] is None


def test_id_too_long_for_button_sends_plain(monkeypatch):
    calls = _capture(monkeypatch)
    assert user_alerts._send_single("t", "1", "msg", "a" * 64, is_owner=True)
    assert calls == [None]
