"""Bridge push modes, with GitHub and ai-sandbox faked."""
from __future__ import annotations

import io
import os
import sys
import urllib.error

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("WORKER_URL", "http://x")
import sandbox_bridge as b  # noqa: E402


class FakeGH:
    def __init__(self, ref_exists=False, pr_exists=False):
        self.calls, self.ref_exists, self.pr_exists = [], ref_exists, pr_exists

    def __call__(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if method == "GET" and path.endswith("/git/ref/heads/main"):
            return {"object": {"sha": "basesha"}}
        if method == "GET" and "/git/ref/heads/workshop/" in path:
            return {"object": {"sha": "oldbranchsha"}}
        if method == "POST" and path.endswith("/git/refs"):
            if self.ref_exists:
                raise urllib.error.HTTPError("u", 422, "exists", {}, io.BytesIO(b""))
            return {}
        if method == "GET" and "/git/commits/" in path:
            return {"tree": {"sha": "treesha"}}
        if path.endswith("/git/blobs"):
            return {"sha": "blobsha"}
        if path.endswith("/git/trees"):
            return {"sha": "newtree"}
        if path.endswith("/git/commits"):
            return {"sha": "newcommitsha"}
        if method == "PATCH":
            return {}
        if path.endswith("/pulls"):
            if self.pr_exists:
                raise urllib.error.HTTPError("u", 422, "exists", {}, io.BytesIO(b""))
            return {"html_url": "https://github.com/o/r/pull/5"}
        raise AssertionError(f"unexpected {method} {path}")


@pytest.fixture()
def setup(monkeypatch):
    monkeypatch.setattr(b, "_changes", lambda sid: [("a.txt", False), ("old.txt", True)])
    monkeypatch.setattr(b, "_sandbox_raw", lambda path, timeout=120: b"data")


def test_pr_mode_pushes_to_task_branch_and_opens_pr(setup, monkeypatch):
    gh = FakeGH()
    monkeypatch.setattr(b, "_gh", gh)
    monkeypatch.setattr(b, "PUSH_MODE", "pr")
    msg = b._push_changes("sid", "o/r", "main", "abc12345")
    assert "pull/5" in msg and "workshop/abc12345" in msg
    paths = [(m, p) for m, p, _ in gh.calls]
    assert ("POST", "/repos/o/r/git/refs") in paths
    assert ("PATCH", "/repos/o/r/git/refs/heads/workshop/abc12345") in paths
    assert not any(m == "PATCH" and p.endswith("heads/main") for m, p in paths)
    pr = next(x for m, p, x in gh.calls if p.endswith("/pulls"))
    assert pr["draft"] is True and pr["base"] == "main" and pr["head"] == "workshop/abc12345"


def test_pr_mode_reuses_existing_branch_and_pr(setup, monkeypatch):
    gh = FakeGH(ref_exists=True, pr_exists=True)
    monkeypatch.setattr(b, "_gh", gh)
    monkeypatch.setattr(b, "PUSH_MODE", "pr")
    msg = b._push_changes("sid", "o/r", "main", "abc12345")
    assert "already exists" in msg
    commit = next(x for m, p, x in gh.calls if p.endswith("/git/commits") and m == "POST")
    assert commit["parents"] == ["oldbranchsha"]


def test_direct_mode_commits_to_chosen_branch(setup, monkeypatch):
    gh = FakeGH()
    monkeypatch.setattr(b, "_gh", gh)
    monkeypatch.setattr(b, "PUSH_MODE", "direct")
    msg = b._push_changes("sid", "o/r", "main", "abc12345")
    paths = [(m, p) for m, p, _ in gh.calls]
    assert ("PATCH", "/repos/o/r/git/refs/heads/main") in paths
    assert not any(p.endswith("/pulls") for _, p in paths)
    assert "o/r@main" in msg
