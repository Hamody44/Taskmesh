"""GitHub connector (server-side token, never exposed to the browser).

Personal-use connector that lets a task read repository files as context and
push the completed result back to a repository. Credentials are read only
from the GITHUB_TOKEN environment variable; the token never appears in API
responses, logs, or frontend code.

API: GitHub REST "Contents" endpoints (https://docs.github.com/rest).
"""
from __future__ import annotations

import base64
from typing import Any

from .config import get_settings
from .http_client import ProviderError, request_json

GITHUB_API_BASE = "https://api.github.com"


class GitHubError(RuntimeError):
    """Raised for configuration, validation, or request failures."""


class GitHubNotConfigured(GitHubError):
    pass


def github_configured() -> bool:
    return bool(get_settings().github_token)


def _headers() -> dict[str, str]:
    settings = get_settings()
    if not settings.github_token:
        raise GitHubNotConfigured(
            "GitHub connector is not configured; set GITHUB_TOKEN."
        )
    return {
        "Authorization": f"Bearer {settings.github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def validate_repo(repo: str) -> str:
    """owner/name — anything else is refused before any request is made."""
    repo = (repo or "").strip().strip("/")
    parts = repo.split("/")
    if (
        len(parts) != 2
        or not all(part and all(c.isalnum() or c in "._-" for c in part) for part in parts)
    ):
        raise GitHubError("اسم المستودع يجب أن يكون بالصيغة owner/repo")
    return repo


def validate_path(path: str) -> str:
    """Repository-relative path; traversal and absolute paths are refused."""
    path = (path or "").strip().lstrip("/")
    if not path or any(part in ("", ".", "..") for part in path.split("/")):
        raise GitHubError("مسار الملف داخل المستودع غير صالح")
    return path


def read_file(repo: str, path: str, ref: str | None = None) -> str:
    """Return the text content of one repository file (UTF-8)."""
    repo = validate_repo(repo)
    path = validate_path(path)
    url = f"{GITHUB_API_BASE}/repos/{repo}/contents/{path}"
    if ref:
        url += f"?ref={ref}"
    try:
        data = request_json("GET", url, headers=_headers(), timeout=30)
    except ProviderError as exc:
        raise GitHubError(f"تعذر قراءة {repo}:{path}: {exc}") from exc
    content = data.get("content")
    encoding = data.get("encoding")
    if not content or encoding != "base64":
        raise GitHubError(f"الملف {repo}:{path} غير مدعوم للقراءة النصية")
    try:
        return base64.b64decode(content).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise GitHubError(f"الملف {repo}:{path} ليس ملفًا نصيًا") from exc


def write_file(repo: str, path: str, content: str, message: str,
               branch: str | None = None) -> dict[str, Any]:
    """Create or update one file; returns the commit info (html_url...)."""
    repo = validate_repo(repo)
    path = validate_path(path)
    url = f"{GITHUB_API_BASE}/repos/{repo}/contents/{path}"
    payload: dict[str, Any] = {
        "message": message[:500],
        "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
    }
    if branch:
        payload["branch"] = branch
    sha: str | None = None
    try:
        existing = request_json("GET", url, headers=_headers(), timeout=30)
        if isinstance(existing, dict) and existing.get("sha"):
            sha = str(existing["sha"])
    except GitHubError:
        sha = None
    if sha:
        payload["sha"] = sha
    try:
        data = request_json("PUT", url, payload=payload, headers=_headers(), timeout=60)
    except ProviderError as exc:
        raise GitHubError(f"تعذر الكتابة إلى {repo}:{path}: {exc}") from exc
    commit = data.get("commit") or {}
    return {
        "commit_sha": str(data.get("sha") or commit.get("sha") or ""),
        "html_url": str(commit.get("html_url") or data.get("html_url") or ""),
    }
