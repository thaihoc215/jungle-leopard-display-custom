"""Claude Code sessions on this machine and the account limits.

Adapted from tzmrit-display (MIT, (c) 2026 Torsten Raudssus), see
THIRD_PARTY_NOTICES.md.

Accounts: every `.claude` folder (the default one and `~/claude-homes/*/.claude`) has
its own sign-in. Two Claude Desktop apps with different accounts still write their
sessions to the shared `~/.claude`, so a session's account is read from its own process.
Sessions: Claude Code writes `sessions/<pid>.json` for every open session.
Limits: read the Claude Code sign-in token and ask the Anthropic API. The token is only
ever placed in the header of that single request, and is never logged or saved.
This API is not officially documented, so it may change; on errors the old numbers stay.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import psutil

from . import host

log = logging.getLogger(__name__)

CLAUDE_DIR = Path.home() / ".claude"
KEYCHAIN_SERVICE = "Claude Code-credentials"
USAGE_URL = "https://api.anthropic.com/api/oauth/usage"

WAITING, WORKING, IDLE = "waiting", "working", "idle"
_ORDER = {WAITING: 0, WORKING: 1, IDLE: 2}
_WAITING_WORDS = {"waiting", "requires_action"}  # new name and old name
# The session file sometimes stays "busy" after the turn has ended, so trust it only
# if the transcript was written within this window.
WORKING_WINDOW = 120.0

_FILETIME_EPOCH = 11_644_473_600  # seconds from 1601 to 1970
_DOTNET_EPOCH = 62_135_596_800    # seconds from year 1 to 1970


@dataclass
class Session:
    name: str
    project: str
    state: str
    active_at: float  # epoch of the latest activity, 0 if unknown
    key: str = ""     # session id, tells apart sessions with the same name
    account: str = "" # account label; list_sessions puts the account id here for the time being


def _is_live(pid: int, proc_start: object) -> bool:
    """The process is alive and is the one that wrote the file (PIDs can be reused)."""
    try:
        created = psutil.Process(pid).create_time()
    except psutil.Error:
        return False
    try:
        ticks = int(str(proc_start)) / 10**7
    except ValueError:
        return True
    local_offset = datetime.fromtimestamp(created).astimezone().utcoffset().total_seconds()
    readings = (created + _FILETIME_EPOCH, created + _DOTNET_EPOCH,
                created + _DOTNET_EPOCH + local_offset)
    return any(abs(ticks - r) <= 2 for r in readings)


@lru_cache(maxsize=256)
def _process_account(pid: int, _proc_start: str) -> str:
    """Account id that Claude Desktop gave the session, empty if started from a terminal.
    Only this variable is kept, never the rest of the environment."""
    try:
        return psutil.Process(pid).environ().get("CLAUDE_CODE_ACCOUNT_UUID", "")
    except (psutil.Error, OSError):
        return ""


_project_dirs: dict[str, tuple[float, Path | None]] = {}


def _project_dir(projects: Path, session_id: str) -> Path | None:
    """Folder holding the session's transcript. Scanning every project is slow, so the
    result is remembered; a new session without a transcript is looked up again after 30 s."""
    found_at, folder = _project_dirs.get(session_id, (float("-inf"), None))
    if folder is None and time.monotonic() - found_at > 30:
        folder = next((p.parent for p in projects.glob(f"*/{session_id}.jsonl")), None)
        _project_dirs[session_id] = (time.monotonic(), folder)
    return folder


def _last_activity(projects: Path, session_id: str) -> tuple[float, bool]:
    """(latest transcript write, whether a subagent is running)."""
    folder = _project_dir(projects, session_id)
    if folder is None:
        return 0.0, False
    newest, agents = 0.0, False
    for path in (folder / f"{session_id}.jsonl",
                 *(folder / session_id / "subagents").glob("agent-*.jsonl")):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        newest = max(newest, mtime)
        agents |= path.name.startswith("agent-") and time.time() - mtime < WORKING_WINDOW
    return newest, agents


def list_sessions(claude_dir: Path = CLAUDE_DIR) -> list[Session]:
    """Open sessions: waiting for you first, then working, then idle (newest first)."""
    sessions = []
    for path in (claude_dir / "sessions").glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # Claude Code is halfway through writing it
        pid = data.get("pid") if isinstance(data, dict) else None
        if not isinstance(pid, int) or not _is_live(pid, data.get("procStart")):
            continue
        session_id = str(data.get("sessionId") or "")
        active, agents = _last_activity(claude_dir / "projects", session_id) if session_id else (0.0, False)
        status = data.get("status")
        if status in _WAITING_WORDS:
            state = WAITING
        elif agents or (status == "busy" and (not active or time.time() - active < WORKING_WINDOW)):
            state = WORKING
        else:
            state = IDLE
        stamp = data.get("statusUpdatedAt") or data.get("updatedAt") or 0
        project = str(data.get("cwd") or "").replace("\\", "/").rstrip("/").split("/")[-1]
        sessions.append(Session(str(data.get("name") or project or f"pid {pid}"), project,
                                state, active or stamp / 1000, session_id,
                                _process_account(pid, str(data.get("procStart")))))
    return _by_urgency(sessions)


def _by_urgency(sessions: list[Session]) -> list[Session]:
    return sorted(sessions, key=lambda s: (_ORDER[s.state], -s.active_at))


# -- accounts --------------------------------------------------------------

PERSONAL, WORK = "Personal", "Work"


@dataclass
class Account:
    id: str
    label: str
    token: str | None = field(repr=False)  # None if expired


def claude_homes() -> list[Path]:
    return [CLAUDE_DIR, *sorted((Path.home() / "claude-homes").glob("*/.claude"))]


def _read_login(claude_dir: Path) -> dict:
    """The sign-in Claude Code saved: in the folder, or on macOS in the keychain for the default folder."""
    try:
        text = (claude_dir / ".credentials.json").read_text(encoding="utf-8")
    except FileNotFoundError:
        text = host.read_keychain(KEYCHAIN_SERVICE) if claude_dir == CLAUDE_DIR else None
        if text is None:
            raise
    return json.loads(text)["claudeAiOauth"]


def read_account(claude_dir: Path) -> Account | None:
    """The sign-in in this folder. Team and Enterprise plans count as work."""
    try:
        oauth = _read_login(claude_dir)
        label = WORK if oauth.get("subscriptionType") in ("team", "enterprise") else PERSONAL
        return Account(str(oauth.get("accountUuid") or claude_dir), label, read_token(claude_dir))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def read_accounts(homes: list[Path] | None = None) -> list[Account]:
    """Each account once, even when it is signed in from several folders."""
    accounts: dict[str, Account] = {}
    for home in claude_homes() if homes is None else homes:
        account = read_account(home)
        if account and not (account.id in accounts and accounts[account.id].token):
            accounts[account.id] = account
    labels: dict[str, int] = {}
    for account in accounts.values():
        count = labels[account.label] = labels.get(account.label, 0) + 1
        if count > 1:
            account.label += f" {count}"
    return list(accounts.values())


def all_sessions(homes: list[Path] | None = None) -> list[Session]:
    """Sessions from every folder, with their account label."""
    homes = claude_homes() if homes is None else homes
    labels = {a.id: a.label for a in read_accounts(homes)}
    sessions = []
    for home in homes:
        owner = read_account(home)
        for session in list_sessions(home):
            session.account = labels.get(session.account or (owner.id if owner else ""), "")
            sessions.append(session)
    return _by_urgency(sessions)


# -- limits --------------------------------------------------------------

@dataclass
class Limit:
    label: str
    percent: float
    resets_at: datetime | None = None


@dataclass
class Limits:
    items: list[Limit] = field(default_factory=list)
    taken_at: float = 0.0
    stale: bool = False
    account: str = ""


def _limit(label: str, percent: object, resets: object) -> Limit | None:
    try:
        value = float(percent)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    try:
        when = datetime.fromisoformat(str(resets))
        when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    except ValueError:
        when = None
    return Limit(label, value, when)


def parse_usage(data: object) -> list[Limit]:
    """Read the API response: prefer the `limits` array, else use the flat fields."""
    if not isinstance(data, dict):
        return []
    found: dict[str, Limit | None] = {}
    scoped = []
    for item in data.get("limits") or []:
        if not isinstance(item, dict):
            continue
        percent, resets = item.get("percent"), item.get("resets_at")
        if item.get("kind") == "session":
            found["session"] = _limit("5 GIỜ", percent, resets)
        elif item.get("kind") == "weekly_all":
            found["weekly"] = _limit("TUẦN", percent, resets)
        elif item.get("kind") == "weekly_scoped":
            model = (item.get("scope") or {}).get("model") or {}
            name = str(model.get("display_name") or "model").removeprefix("Claude ")
            scoped.append(_limit(f"TUẦN {name.upper()}", percent, resets))
    for key, bucket, label in (("session", "five_hour", "5 GIỜ"), ("weekly", "seven_day", "TUẦN")):
        flat = data.get(bucket)
        if not found.get(key) and isinstance(flat, dict):
            found[key] = _limit(label, flat.get("utilization"), flat.get("resets_at"))
    return [x for x in (found.get("session"), found.get("weekly"), *scoped) if x]


def read_token(claude_dir: Path = CLAUDE_DIR) -> str | None:
    """A token that is still valid, or None. Never refreshes it: that is Claude Code's job."""
    try:
        oauth = _read_login(claude_dir)
        if oauth.get("expiresAt", float("inf")) <= time.time() * 1000:
            return None
        return oauth["accessToken"] or None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Do not follow redirects, so the token is never sent to another server."""

    def redirect_request(self, *args, **kwargs):
        return None


def fetch_usage(token: str) -> list[Limit]:
    request = urllib.request.Request(USAGE_URL, headers={
        "Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20"})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as response:
        return parse_usage(json.load(response))


class LimitsPoller:
    """Asks the API sparingly; repeated failures back off to once every 30 minutes."""

    INTERVAL = 120.0
    MAX_INTERVAL = 1800.0

    def __init__(self, fetch=fetch_usage, token=read_token, clock=time.monotonic, account: str = ""):
        self._fetch, self._token, self._clock = fetch, token, clock
        self._next = float("-inf")
        self._failures = 0
        self._expired = False
        self.value = Limits(account=account)

    def poll(self) -> Limits:
        if self._clock() < self._next:
            return self.value
        token = self._token()
        if not token:  # no network call was made, so no back-off: check again next time
            if not self._expired:
                log.warning("%s sign-in is missing or expired, waiting for it to be refreshed", self.value.account)
            self._expired = True
            self.value = replace(self.value, stale=True)
            return self.value
        self._expired = False
        items: list[Limit] = []
        reason = "no numbers in the response"
        try:
            items = self._fetch(token)
        except urllib.error.HTTPError as exc:
            reason = f"HTTP {exc.code}"
        except Exception as exc:  # log only the error name, never the request
            reason = type(exc).__name__
        if items:
            self._failures = 0
            self.value = Limits(items, time.time(), account=self.value.account)
        else:
            self._failures += 1
            self.value = replace(self.value, stale=True)
            log.warning("could not get the %s limits: %s", self.value.account, reason)
        delay = min(self.MAX_INTERVAL, self.INTERVAL * 2 ** max(0, self._failures - 1))
        self._next = self._clock() + delay
        return self.value


class AccountsPoller:
    """Limits of every account. Kept by account id, so when a folder switches sign-in
    the old account's numbers are not shown for the new one."""

    def __init__(self, accounts=read_accounts, fetch=fetch_usage, clock=time.monotonic):
        self._accounts, self._fetch, self._clock = accounts, fetch, clock
        self._tokens: dict[str, str | None] = {}
        self._pollers: dict[str, LimitsPoller] = {}

    def poll(self) -> list[Limits]:
        accounts = self._accounts()
        self._tokens = {a.id: a.token for a in accounts}
        result = []
        for account in accounts:
            if account.id not in self._pollers:
                self._pollers[account.id] = LimitsPoller(
                    self._fetch, lambda key=account.id: self._tokens.get(key), self._clock, account.label)
            result.append(replace(self._pollers[account.id].poll(), account=account.label))
        return result
