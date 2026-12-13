"""Interactive terminal bridge to the ai-sandbox service.

The browser talks only to workshop; workshop forwards commands to ai-sandbox
using its SANDBOX_URL and SANDBOX_TOKEN, which never reach the client.
Gated by ENABLE_INTERACTIVE_TERMINAL (default false). Working directory is
preserved between commands via a state file inside the session folder.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from .config import get_settings

SESSION_ID_RE = re.compile(r"^[a-f0-9]{16}$")
MAX_COMMAND_CHARS = 20_000
DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 300
CWD_FILE = ".terminal_cwd"


class TerminalError(Exception):
    """The ai-sandbox service is unreachable or returned an error."""


def enabled() -> bool:
    settings = get_settings()
    return bool(settings.enable_interactive_terminal and settings.sandbox_url)


def validate_session(session_id: str) -> None:
    if not SESSION_ID_RE.fullmatch(session_id or ""):
        raise ValueError("معرّف جلسة غير صالح")


def _base_url() -> str:
    """Normalize SANDBOX_URL: default the scheme to https and strip the
    trailing slash, so a value typed without 'https://' still works."""
    url = get_settings().sandbox_url.strip()
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url.rstrip("/")


def _call(path: str, payload: dict | None = None, method: str = "POST",
          timeout: int = 60, raw: bytes | None = None) -> dict | bytes:
    settings = get_settings()
    data = raw if raw is not None else (
        json.dumps(payload).encode() if payload is not None else None
    )
    headers: dict[str, str] = {}
    if settings.sandbox_token:
        headers["Authorization"] = f"Bearer {settings.sandbox_token}"
    if data is not None and raw is None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        f"{_base_url()}{path}", data=data, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            if resp.headers.get_content_type() == "application/json":
                return json.loads(body.decode() or "{}")
            return body
    except urllib.error.HTTPError as exc:
        try:
            detail = str(json.loads(exc.read().decode()).get("error") or "")
        except Exception:
            detail = ""
        raise TerminalError(f"ai-sandbox: HTTP {exc.code} {detail}".strip()) from exc
    except (OSError, TimeoutError) as exc:
        raise TerminalError(f"تعذر الاتصال بخدمة ai-sandbox: {exc}") from exc


def create_session() -> str:
    result = _call("/sessions", {}, timeout=30)
    if not isinstance(result, dict) or not result.get("id"):
        raise TerminalError("رد غير متوقع من ai-sandbox عند إنشاء الجلسة")
    return str(result["id"])


def delete_session(session_id: str) -> None:
    validate_session(session_id)
    _call(f"/sessions/{session_id}", method="DELETE", timeout=30)


def exec_command(session_id: str, command: str, timeout: int = DEFAULT_TIMEOUT) -> dict:
    """Run a command in the session, restoring the previous working directory
    first and saving the new one, so `cd` persists across terminal commands."""
    validate_session(session_id)
    command = command[:MAX_COMMAND_CHARS]
    if not command.strip():
        raise ValueError("الأمر فارغ")
    timeout = max(1, min(int(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
    wrapped = (
        f'cd "$(cat {CWD_FILE} 2>/dev/null || echo /work)" 2>/dev/null || true; '
        f"{command}\n"
        f"__st=$?; pwd > {CWD_FILE} 2>/dev/null || true; exit $__st"
    )
    result = _call(
        f"/sessions/{session_id}/exec",
        {"command": wrapped, "timeout": timeout},
        timeout=timeout + 30,
    )
    if not isinstance(result, dict):
        raise TerminalError("رد غير متوقع من ai-sandbox")
    try:
        cwd = _call(
            f"/sessions/{session_id}/file?path={urllib.parse.quote(CWD_FILE)}",
            method="GET", timeout=30,
        )
        result["cwd"] = (
            cwd.decode(errors="replace").strip() if isinstance(cwd, bytes) else "/work"
        ) or "/work"
    except TerminalError:
        result["cwd"] = "/work"
    return result
