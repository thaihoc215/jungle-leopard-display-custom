"""ChatGPT limits, read with the Codex CLI sign-in in `~/.codex/auth.json`.

This API is not officially documented, so it may change; on errors the old numbers stay.
The token is only ever placed in the header of a single request to chatgpt.com, and is
never logged or saved. It is never refreshed here: that is the Codex CLI's job.
"""

from __future__ import annotations

import base64
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .claude import Limit, Limits, LimitsPoller, NoRedirect

CODEX_DIR = Path.home() / ".codex"
USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"
LABEL = "GPT"
# Identified by length, because "primary" is sometimes the 5-hour limit and sometimes the weekly one
_WINDOWS = {5 * 3600: "5 GIỜ", 7 * 86400: "TUẦN"}


def _expires_at(token: str) -> float:
    """Expiry stored in the token (JWT); if unreadable, treat it as still valid."""
    try:
        body = token.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))["exp"])
    except (IndexError, ValueError, KeyError, TypeError):
        return float("inf")


def read_login(codex_dir: Path = CODEX_DIR) -> tuple[str, str] | None:
    """(token, account id), or None if not signed in or the token has expired."""
    try:
        tokens = json.loads((codex_dir / "auth.json").read_text(encoding="utf-8"))["tokens"]
        token, account = tokens["access_token"], str(tokens.get("account_id") or "")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return (token, account) if token and _expires_at(token) > time.time() else None


def parse_usage(data: object) -> list[Limit]:
    windows = data.get("rate_limit") if isinstance(data, dict) else None
    found = {}
    for key in ("primary_window", "secondary_window"):
        window = windows.get(key) if isinstance(windows, dict) else None
        if not isinstance(window, dict):
            continue
        label = _WINDOWS.get(window.get("limit_window_seconds"))
        try:
            percent = float(window["used_percent"])
        except (KeyError, TypeError, ValueError):
            continue
        reset = window.get("reset_at")
        if label:
            found[label] = Limit(label, percent, datetime.fromtimestamp(reset, timezone.utc) if reset else None)
    return [found[label] for label in _WINDOWS.values() if label in found]


def fetch_usage(login: tuple[str, str]) -> list[Limit]:
    token, account = login
    request = urllib.request.Request(USAGE_URL, headers={
        "Authorization": f"Bearer {token}", "ChatGPT-Account-Id": account, "User-Agent": "codex-cli"})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as response:
        return parse_usage(json.load(response))


class CodexPoller:
    """An empty list if this machine never signed in to Codex, so no blank GPT panel appears."""

    def __init__(self, codex_dir: Path = CODEX_DIR, fetch=fetch_usage, clock=time.monotonic):
        self._file = codex_dir / "auth.json"
        self._poller = LimitsPoller(fetch, lambda: read_login(codex_dir), clock, LABEL)

    def poll(self) -> list[Limits]:
        return [self._poller.poll()] if self._file.exists() else []
