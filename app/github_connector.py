"""GitHub connector (server-side token, never exposed to the browser).

Personal-use connector that lets a task read repository files as context and
push the completed result back to a repository. Credentials are read only
from the GITHUB_TOKEN environment variable; the token never appears in API
responses, logs, or frontend code.

API: GitHub REST "Contents" endpoints (https://docs.github.com/rest).
"""
from __future__ import annotations

import base64
from urllib.parse import quote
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


def validate_branch(branch: str) -> str:
    """Conservative branch-name check; the branch is embedded in API URLs."""
    branch = (branch or "").strip()
    if (
        not branch
        or len(branch) > 200
        or branch.startswith("/")
        or branch.endswith("/")
        or ".." in branch
        or any(c in branch for c in " ~^:?*[\\]@#{}`")
    ):
        raise GitHubError("اسم الفرع غير صالح")
    return branch


def list_branches(repo: str) -> list[dict[str, Any]]:
    """Branches of a repository, default branch first when identifiable."""
    repo = validate_repo(repo)
    url = f"{GITHUB_API_BASE}/repos/{repo}/branches?per_page=100"
    try:
        data = request_json("GET", url, headers=_headers(), timeout=30)
    except ProviderError as exc:
        raise GitHubError(f"تعذر جلب الفروع: {exc}") from exc
    return [
        {
            "name": str(item.get("name", "")),
            "commit_sha": str((item.get("commit") or {}).get("sha", "")),
        }
        for item in data
        if item.get("name")
    ]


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


_LIST_REPOS_URL = f"{GITHUB_API_BASE}/user/repos?per_page=100&sort=updated&affiliation=owner"


def list_user_repos() -> list[dict[str, Any]]:
    """Repos the token can access; used only to fill the repo picker."""
    try:
        data = request_json("GET", _LIST_REPOS_URL, headers=_headers(), timeout=30)
    except ProviderError as exc:
        raise GitHubError(f"تعذر جلب قائمة المستودعات: {exc}") from exc
    return [
        {"full_name": str(item.get("full_name", "")), "private": bool(item.get("private"))}
        for item in data
        if item.get("full_name")
    ]


# Skipped when reading a whole repository: VCS internals, dependency locks,
# and file types the executors cannot read as text anyway.
_SKIP_TREE_PREFIXES = (".git/", "node_modules/", "__pycache__/", "dist/", "build/")
_SKIP_TREE_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".svg", ".pdf",
    ".zip", ".tar", ".gz", ".7z", ".rar", ".mp3", ".mp4", ".wav",
    ".woff", ".woff2", ".ttf", ".eot", ".otf", ".exe", ".dll", ".so",
    ".pyc", ".class", ".jar", ".lock",
)
_SKIP_TREE_NAMES = ("package-lock.json", "yarn.lock", "poetry.lock", "Pipfile.lock")
_MAX_RAW_FILE_CHARS = 100_000


def read_repo_files(repo: str, ref: str | None = None,
                    budget_chars: int = 12_000) -> str:
    """Read the repository's text files as one context block, bounded by
    budget_chars. README comes first, then the rest alphabetically. Binary
    and oversized files are skipped silently; the total cap is always kept.
    """
    repo = validate_repo(repo)
    url = f"{GITHUB_API_BASE}/repos/{repo}/git/trees/{ref or 'HEAD'}?recursive=1"
    try:
        tree = request_json("GET", url, headers=_headers(), timeout=60)
    except ProviderError as exc:
        raise GitHubError(f"تعذر قراءة شجرة المستودع {repo}: {exc}") from exc

    def wanted(entry: dict[str, Any]) -> bool:
        path = str(entry.get("path", ""))
        if entry.get("type") != "blob":
            return False
        if int(entry.get("size", 0)) > _MAX_RAW_FILE_CHARS:
            return False
        lowered = path.lower()
        if any(lowered.startswith(prefix) for prefix in _SKIP_TREE_PREFIXES):
            return False
        if lowered in _SKIP_TREE_NAMES or lowered.endswith(_SKIP_TREE_SUFFIXES):
            return False
        return True

    paths = [str(entry["path"]) for entry in tree.get("tree", []) if wanted(entry)]
    paths.sort(key=lambda p: (0 if p.lower() == "readme.md" else 1, p))

    lines: list[str] = []
    truncated = bool(tree.get("truncated"))
    remaining = max(0, budget_chars)
    for path in paths:
        if remaining <= 0:
            lines.append(f"[تم تخطي {path}: بلغ حد سياق GitHub]")
            continue
        try:
            content = read_file(repo, path)
        except GitHubError:
            continue
        if len(content) > remaining:
            content = content[:remaining] + "\n… [تم اقتطاع المحتوى]"
        remaining -= len(content)
        lines.append(f"--- {path} ---\n{content}")
    if truncated:
        lines.append("[تحذير: قائمة ملفات المستودع مقتطعة من GitHub؛ قد تُغفل بعض الملفات]")
    return "\n\n".join(lines)


def write_file(repo: str, path: str, content: str, message: str,
               branch: str | None = None) -> dict[str, Any]:
    """Create or update one file; returns the commit info (html_url...)."""
    repo = validate_repo(repo)
    path = validate_path(path)
    url = f"{GITHUB_API_BASE}/repos/{repo}/contents/{path}"
    if branch:
        url += f"?ref={quote(branch, safe='')}"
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
