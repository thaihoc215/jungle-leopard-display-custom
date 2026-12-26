import json
import os
import time
import urllib.error

import psutil
import pytest

from jungle_display import claude


@pytest.fixture
def home(tmp_path, monkeypatch):
    # The tests may themselves be running inside a real Claude session
    monkeypatch.setattr(claude, "_process_account", lambda pid, start: "")
    claude._project_dirs.clear()
    (tmp_path / "sessions").mkdir()
    (tmp_path / "projects" / "p").mkdir(parents=True)
    return tmp_path


def add(home, name, status, age=0.0, start=None, pid=None):
    pid = pid or os.getpid()
    created = psutil.Process().create_time() if start is None else start
    (home / "sessions" / f"{name}.json").write_text(json.dumps({
        "pid": pid, "sessionId": name, "name": name, "cwd": "C:\\work\\repo", "status": status,
        "procStart": str(int((created + claude._FILETIME_EPOCH) * 10**7))}), encoding="utf-8")
    log = home / "projects" / "p" / f"{name}.jsonl"
    log.write_text("{}")
    os.utime(log, (time.time() - age,) * 2)


def test_sessions_are_ordered_by_urgency(home):
    add(home, "idle-old", "idle", 900)
    add(home, "idle-new", "idle", 60)
    add(home, "busy", "busy", 5)
    add(home, "ask", "waiting", 300)
    got = claude.list_sessions(home)
    assert [s.name for s in got] == ["ask", "busy", "idle-new", "idle-old"]
    assert [s.state for s in got[:3]] == [claude.WAITING, claude.WORKING, claude.IDLE]
    assert got[0].project == "repo"


def test_stuck_busy_is_idle_unless_a_subagent_runs(home):
    add(home, "stuck", "busy", 3600)
    assert claude.list_sessions(home)[0].state == claude.IDLE
    folder = home / "projects" / "p" / "stuck" / "subagents"
    folder.mkdir(parents=True)
    (folder / "agent-1.jsonl").write_text("{}")
    assert claude.list_sessions(home)[0].state == claude.WORKING


def test_dead_or_reused_pid_and_broken_files_are_ignored(home):
    add(home, "reused", "busy", start=1_000_000_000)
    (home / "sessions" / "half.json").write_text('{"pid": 1')
    assert claude.list_sessions(home) == []


def test_parse_usage_array_flat_and_junk():
    flat = {"five_hour": {"utilization": 14.0, "resets_at": "2026-12-22T19:40:00Z"},
            "seven_day": {"utilization": 33, "resets_at": None}}
    assert [(x.label, x.percent) for x in claude.parse_usage(flat)] == [("5 GIỜ", 14), ("TUẦN", 33)]
    typed = {"limits": [{"kind": "weekly_scoped", "percent": 7, "scope": {"model": {"display_name": "Claude Opus"}}},
                        {"kind": "session", "percent": 0, "resets_at": "x"}], **flat}
    assert [(x.label, x.percent) for x in claude.parse_usage(typed)] == [
        ("5 GIỜ", 0), ("TUẦN", 33), ("TUẦN OPUS", 7)]
    assert claude.parse_usage(None) == claude.parse_usage({"limits": [None]}) == []


def test_expired_or_missing_token_is_not_used(tmp_path):
    assert claude.read_token(tmp_path) is None
    path = tmp_path / ".credentials.json"
    for delta, expected in ((-1000, None), (60_000, "fake-token")):
        path.write_text(json.dumps({"claudeAiOauth": {
            "accessToken": "fake-token", "expiresAt": time.time() * 1000 + delta}}))
        assert claude.read_token(tmp_path) == expected


def test_poller_keeps_old_value_backs_off_and_never_logs_the_token(caplog):
    now, calls, fail = [0.0], [], [False]

    def fetch(token):
        calls.append(now[0])
        if fail[0]:
            raise urllib.error.HTTPError("url", 429, token, {}, None)
        return [claude.Limit("5 GIỜ", 10)]

    poller = claude.LimitsPoller(fetch, lambda: "secret-token", lambda: now[0])
    assert not poller.poll().stale
    fail[0] = True
    for now[0] in range(0, 8000, 5):
        value = poller.poll()
    assert value.stale and value.items[0].percent == 10
    gaps = [b - a for a, b in zip(calls, calls[1:])]
    assert gaps[:5] == [120, 120, 240, 480, 960] and max(gaps) <= 1800
    assert "429" in caplog.text and "secret-token" not in caplog.text


def test_token_does_not_follow_redirects():
    assert claude.NoRedirect().redirect_request() is None


def login(home, account, plan, hours=1.0):
    home.mkdir(parents=True, exist_ok=True)
    (home / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
        "accessToken": f"token-{account}", "accountUuid": account, "subscriptionType": plan,
        "expiresAt": (time.time() + hours * 3600) * 1000}}))


def test_accounts_are_named_by_plan_and_listed_once(tmp_path):
    a, b, c = (tmp_path / n for n in "abc")
    login(a, "me", "pro")
    login(b, "job", "team", hours=-1)
    login(c, "job", "team")
    got = claude.read_accounts([a, b, c, tmp_path / "missing"])
    assert [(x.id, x.label, x.token) for x in got] == [
        ("me", claude.PERSONAL, "token-me"), ("job", claude.WORK, "token-job")]
    assert "token-" not in repr(got)
    login(b, "me2", "max")
    assert [x.label for x in claude.read_accounts([a, b])] == ["Personal", "Personal 2"]


def test_sessions_are_labelled_by_process_then_by_folder(home, tmp_path, monkeypatch):
    work = tmp_path / "work"
    (work / "sessions").mkdir(parents=True)
    (work / "projects" / "p").mkdir(parents=True)
    login(home, "me", "pro")
    login(work, "job", "team")
    add(home, "desktop-work", "idle", 10)
    monkeypatch.setattr(claude, "_process_account", lambda pid, start: "job")
    assert [(s.name, s.account) for s in claude.all_sessions([home, work])] == [("desktop-work", "Work")]
    monkeypatch.setattr(claude, "_process_account", lambda pid, start: "")
    add(work, "terminal-work", "waiting", 20)
    assert [(s.name, s.account) for s in claude.all_sessions([home, work])] == [
        ("terminal-work", "Work"), ("desktop-work", "Personal")]
    monkeypatch.setattr(claude, "_process_account", lambda pid, start: "someone-else")
    assert {s.account for s in claude.all_sessions([home, work])} == {""}


def test_each_account_keeps_its_own_limits(caplog):
    now, sent = [0.0], []
    accounts = [claude.Account("me", "Personal", "t-me"), claude.Account("job", "Work", "t-job")]
    percent = {"t-me": 14, "t-job": 60, "t-new": 1}

    def fetch(token):
        sent.append(token)
        return [claude.Limit("5 GIỜ", percent[token])]

    poller = claude.AccountsPoller(lambda: accounts, fetch, lambda: now[0])
    read = lambda: [(x.account, x.items[0].percent, x.stale) for x in poller.poll()]
    assert read() == [("Personal", 14, False), ("Work", 60, False)]
    accounts[1].token, now[0] = None, 130  # expired: keep the old numbers, no network call
    assert read() == [("Personal", 14, False), ("Work", 60, True)] and sent.count("t-job") == 1
    accounts[1].token, now[0] = "t-job", 135  # once refreshed, fetch again right away
    assert read()[1] == ("Work", 60, False)
    accounts[0] = claude.Account("new", "Personal", "t-new")  # the folder switched sign-in
    assert read()[0] == ("Personal", 1, False)
    assert "t-job" not in caplog.text


def test_keychain_is_used_only_for_the_default_folder_without_a_file(tmp_path, monkeypatch):
    def login(token):
        return json.dumps({"claudeAiOauth": {"accessToken": token, "subscriptionType": "max"}})

    default, other = tmp_path / "default", tmp_path / "other"
    default.mkdir()
    other.mkdir()
    monkeypatch.setattr(claude, "CLAUDE_DIR", default)
    monkeypatch.setattr(claude.host, "read_keychain", lambda service: login("from keychain"))
    assert claude.read_account(default).token == claude.read_token(default) == "from keychain"
    assert claude.read_account(other) is None and claude.read_token(other) is None
    (default / ".credentials.json").write_text(login("from file"))
    assert claude.read_token(default) == "from file"
    (default / ".credentials.json").unlink()
    monkeypatch.setattr(claude.host, "read_keychain", lambda service: None)
    assert claude.read_account(default) is None and claude.read_token(default) is None
