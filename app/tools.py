"""Tools registry: what ai-sandbox can run (python, git, blender, godot…).

Metadata comes from ai-sandbox's protected GET /tools endpoint and is
cached in AppState so list views never trigger expensive detection. The
registry never causes execution: explanation-only requests ignore it.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from sqlalchemy.orm import Session

from .models import AppState
from .tasks import now

TOOLS_CACHE_KEY = "sandbox_tools_cache"
DEFAULT_CACHE_SECONDS = 300

HEAVY_TOOLS = {"blender", "godot"}
DEFAULT_TIMEOUTS = {"blender": 600, "godot": 600, "python": 300, "git": 120,
                    "bash": 300, "archive": 120}

CAPABILITIES = {
    "python": ["python_script"],
    "git": ["clone", "branch", "commit"],
    "blender": ["background_render", "python_script", "blend_file"],
    "godot": ["headless", "gdscript", "project_import"],
    "bash": ["shell", "script"],
    "archive": ["zip", "extract"],
}

ALLOWED_EXTENSIONS = {
    "python": [".py"],
    "git": [".git"],
    "blender": [".blend", ".py", ".png", ".jpg"],
    "godot": [".gd", ".tscn", ".tres", ".godot"],
    "bash": [".sh"],
    "archive": [".zip", ".tar", ".gz"],
}


def sandbox_base_url() -> str:
    return (os.environ.get("SANDBOX_URL") or "").rstrip("/")


def fetch_tools(timeout: float = 5.0) -> dict[str, Any] | None:
    """Ask ai-sandbox for its tool inventory. Returns None when the sandbox
    is unreachable or the endpoint is absent (older deployment)."""
    base = sandbox_base_url()
    if not base:
        return None
    request = urllib.request.Request(f"{base}/tools", method="GET")
    token = os.environ.get("SANDBOX_TOKEN") or ""
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("tools"), list) else None


def _normalize(tool: dict[str, Any]) -> dict[str, Any]:
    tool_id = str(tool.get("id") or tool.get("name") or "")[:40]
    return {
        "id": tool_id,
        "label": str(tool.get("label") or tool_id)[:60],
        "available": bool(tool.get("available", False)),
        "version": str(tool.get("version") or "")[:40],
        "supports": [str(item)[:40] for item in (tool.get("supports") or [])][:10],
        "heavy": bool(tool.get("heavy", tool_id in HEAVY_TOOLS)),
        "default_timeout_seconds": int(tool.get("default_timeout_seconds")
                                       or DEFAULT_TIMEOUTS.get(tool_id, 300)),
        "allowed_extensions": list(ALLOWED_EXTENSIONS.get(tool_id, [])),
        "requires_sandbox": True,
    }


def registry(session: Session, *, refresh: bool = False) -> dict[str, Any]:
    """Current registry: cached AppState snapshot refreshed from the sandbox
    when stale. Never raises; an unreachable sandbox yields stale data plus
    an explicit unavailable flag."""
    record = session.get(AppState, TOOLS_CACHE_KEY)
    cached = None
    if record is not None:
        try:
            cached = json.loads(record.value)
        except ValueError:
            cached = None
    if cached and not refresh and now() - cached.get("ts", 0) < DEFAULT_CACHE_SECONDS:
        return {"tools": cached["tools"], "available": True,
                "cached": True, "checked_at": cached["ts"]}
    data = fetch_tools()
    if data is not None:
        tools = [_normalize(item) for item in data["tools"] if isinstance(item, dict)]
        snapshot = {"tools": tools, "ts": now()}
        value = json.dumps(snapshot, ensure_ascii=False)
        if record is None:
            session.add(AppState(key=TOOLS_CACHE_KEY, value=value))
        else:
            record.value = value
        session.flush()
        return {"tools": tools, "available": True, "cached": False,
                "checked_at": snapshot["ts"]}
    if cached:
        return {"tools": cached["tools"], "available": False,
                "cached": True, "checked_at": cached["ts"]}
    return {"tools": [], "available": False, "cached": False, "checked_at": None}


def tool_info(session: Session, tool_id: str) -> dict[str, Any] | None:
    for tool in registry(session)["tools"]:
        if tool["id"] == tool_id:
            return tool
    return None


def heavy_job(session: Session, script: str) -> bool:
    """True when a script clearly uses a heavy tool (Blender/Godot); used to
    pick a longer default timeout. Pure text matching — never executes."""
    lowered = (script or "").lower()
    return "blender" in lowered or "godot" in lowered


def serialize_tools(result: dict[str, Any]) -> dict[str, Any]:
    return result
