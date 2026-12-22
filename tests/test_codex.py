import base64
import json
import time

import pytest

from jungle_display import codex


def jwt(expires):
    body = base64.urlsafe_b64encode(json.dumps({"exp": expires}).encode()).decode().rstrip("=")
    return f"head.{body}.sign"


def login(folder, token):
    (folder / "auth.json").write_text(json.dumps({"tokens": {"access_token": token, "account_id": "acc"}}))


def window(seconds, percent, reset=1_800_000_000):
    return {"limit_window_seconds": seconds, "used_percent": percent, "reset_at": reset}


def test_windows_are_recognised_by_length_not_by_name():
    data = {"rate_limit": {"primary_window": window(604800, 31), "secondary_window": window(18000, 12.4, None)}}
    got = codex.parse_usage(data)
    assert [(x.label, x.percent) for x in got] == [("5 GIỜ", 12.4), ("TUẦN", 31)]
    assert got[0].resets_at is None and got[1].resets_at.year == 2027
    weekly = codex.parse_usage({"rate_limit": {"primary_window": window(604800, 5), "secondary_window": None}})
    assert [x.label for x in weekly] == ["TUẦN"]


@pytest.mark.parametrize("junk", [None, [], {}, {"rate_limit": None}, {"rate_limit": {"primary_window": 3}},
                                  {"rate_limit": {"primary_window": {"limit_window_seconds": 18000}}},
                                  {"rate_limit": {"primary_window": window(60, 1)}}])
def test_unknown_answers_give_no_numbers(junk):
    assert codex.parse_usage(junk) == []


def test_only_a_valid_login_is_used(tmp_path):
    assert codex.read_login(tmp_path) is None
    login(tmp_path, jwt(time.time() - 5))
    assert codex.read_login(tmp_path) is None
    good = jwt(time.time() + 500)
    login(tmp_path, good)
    assert codex.read_login(tmp_path) == (good, "acc")
    login(tmp_path, "not-a-jwt")
    assert codex.read_login(tmp_path) == ("not-a-jwt", "acc")


def test_poller_is_silent_without_codex_and_never_logs_the_token(tmp_path, caplog):
    def broken(_login):
        raise OSError("secret-token")

    poller = codex.CodexPoller(tmp_path, broken)
    assert poller.poll() == [] and not caplog.records
    login(tmp_path, "secret-token")
    [limits] = poller.poll()
    assert limits.account == "GPT" and limits.stale and not limits.items
    assert "GPT" in caplog.text and "secret-token" not in caplog.text
