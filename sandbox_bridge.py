"""Bridge between workshop and the ai-sandbox service.

Behaves like sandbox_worker.py (claims script jobs from workshop and reports
results) but executes each script inside ai-sandbox (bubblewrap) over HTTP
instead of on the local machine. Standard library only.

Environment:
    WORKER_URL, WORKER_TOKEN   workshop-web URL and its WORKER_TOKEN
    SANDBOX_URL, SANDBOX_TOKEN ai-sandbox URL and its API_TOKEN (optional)
    GITHUB_TOKEN               token with Contents + Pull requests write (repo tasks)
    SANDBOX_PUSH_MODE          "pr" (default: push to workshop/<task> + open a draft PR)
                               or "direct" (commit straight to the chosen branch)
    SANDBOX_POLL_INTERVAL (5), SANDBOX_RUN_TIMEOUT (300), SANDBOX_MAX_OUTPUT (100000)
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

WORKER_URL = (os.getenv("WORKER_URL") or "").rstrip("/")
WORKER_TOKEN = os.getenv("WORKER_TOKEN") or ""
SANDBOX_URL = (os.getenv("SANDBOX_URL") or "").rstrip("/")
SANDBOX_TOKEN = os.getenv("SANDBOX_TOKEN") or ""
POLL_INTERVAL = float(os.getenv("SANDBOX_POLL_INTERVAL", "5"))
RUN_TIMEOUT = int(float(os.getenv("SANDBOX_RUN_TIMEOUT", "300")))
MAX_OUTPUT = int(os.getenv("SANDBOX_MAX_OUTPUT", "100000"))
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN") or ""
PUSH_MODE = (os.getenv("SANDBOX_PUSH_MODE") or "pr").lower()  # "pr" (default) or "direct"
MAX_PUSH_BYTES = int(os.getenv("SANDBOX_MAX_PUSH_BYTES", str(50 * 1024 * 1024)))
SCRIPT_NAME = ".sandbox_script.py"
WORKER_ID = os.getenv("WORKER_ID") or f"bridge-{os.getpid()}"


def _call(base, path, payload=None, headers=None, method=None, raw=None, timeout=60):
    data = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else None)
    hdrs = {"Content-Type": "application/json"} if raw is None else {}
    hdrs.update(headers or {})
    req = urllib.request.Request(f"{base}{path}", data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode() or "{}")


def _worker(path, payload):
    return _call(WORKER_URL, path, payload, {"X-Worker-Token": WORKER_TOKEN}, "POST")


def _sandbox(path, payload=None, method="POST", raw=None, timeout=60):
    headers = {"Authorization": f"Bearer {SANDBOX_TOKEN}"} if SANDBOX_TOKEN else {}
    return _call(SANDBOX_URL, path, payload, headers, method, raw, timeout)


def _sandbox_raw(path, timeout=120):
    headers = {"Authorization": f"Bearer {SANDBOX_TOKEN}"} if SANDBOX_TOKEN else {}
    req = urllib.request.Request(f"{SANDBOX_URL}{path}", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _exec(sid, command, timeout, env=None):
    return _sandbox(
        f"/sessions/{sid}/exec",
        {"command": command, "timeout": timeout, "env": env or {}},
        timeout=timeout + 30,
    )


def _gh(method, path, payload=None):
    req = urllib.request.Request(
        f"https://api.github.com{path}",
        data=json.dumps(payload).encode() if payload is not None else None,
        method=method,
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "workshop-sandbox-bridge",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode() or "{}")


def _clone(sid, repo, branch):
    """Shallow, single-branch clone into the (empty) session folder. The token
    is passed only to this command, via an env var and a one-off -c header, so
    it is never written to disk and never present when the script runs."""
    auth = base64.b64encode(f"x-access-token:{GITHUB_TOKEN}".encode()).decode()
    ref = f"--branch {branch}" if branch else ""
    cmd = (
        'git -c "http.extraheader=Authorization: Basic $GH_AUTH" clone --depth 1 '
        f"--single-branch {ref} https://github.com/{repo}.git ."
    )
    res = _exec(sid, cmd, 600, {"GH_AUTH": auth})
    if res.get("exit_code") != 0:
        raise RuntimeError("git clone failed: " + (res.get("stderr") or "")[-300:].replace(auth, "***"))
    _exec(sid, f"printf '%s\\n' {SCRIPT_NAME} >> .git/info/exclude", 30)


def _changes(sid):
    """(path, deleted) pairs from git status, ignoring .git itself."""
    res = _exec(sid, "git status --porcelain=v1 -z --untracked-files=all --no-renames", 120)
    out, items = (res.get("stdout") or ""), []
    for entry in out.split("\0"):
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if path.startswith(".git/") or path == SCRIPT_NAME:
            continue
        items.append((path, "D" in code))
    return items


def _push_changes(sid, repo, branch, task_note):
    items = _changes(sid)
    if not items:
        return "لا توجد تغييرات للرفع إلى GitHub."
    if not branch:
        branch = _gh("GET", f"/repos/{repo}")["default_branch"]
    tree, total = [], 0
    for path, deleted in items:
        if deleted:
            tree.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
            continue
        data = _sandbox_raw(f"/sessions/{sid}/file?path=" + urllib.parse.quote(path))
        total += len(data)
        if total > MAX_PUSH_BYTES:
            raise RuntimeError(f"changes exceed {MAX_PUSH_BYTES} bytes; nothing pushed")
        blob = _gh("POST", f"/repos/{repo}/git/blobs",
                   {"content": base64.b64encode(data).decode(), "encoding": "base64"})
        tree.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
    q = lambda b: urllib.parse.quote(b, safe="/")
    base_head = _gh("GET", f"/repos/{repo}/git/ref/heads/{q(branch)}")["object"]["sha"]
    target, head = branch, base_head
    if PUSH_MODE == "pr":
        task_note = re.sub(r"[^A-Za-z0-9_.-]", "", task_note) or "task"
        target = f"workshop/{task_note}"
        try:
            _gh("POST", f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{target}", "sha": base_head})
        except urllib.error.HTTPError as exc:
            if exc.code != 422:  # 422: branch from an earlier attempt exists; build on it
                raise
            head = _gh("GET", f"/repos/{repo}/git/ref/heads/{q(target)}")["object"]["sha"]
    base_tree = _gh("GET", f"/repos/{repo}/git/commits/{head}")["tree"]["sha"]
    new_tree = _gh("POST", f"/repos/{repo}/git/trees", {"base_tree": base_tree, "tree": tree})["sha"]
    commit = _gh("POST", f"/repos/{repo}/git/commits", {
        "message": f"workshop sandbox: {task_note}"[:200],
        "tree": new_tree, "parents": [head],
    })["sha"]
    _gh("PATCH", f"/repos/{repo}/git/refs/heads/{q(target)}", {"sha": commit})
    msg = f"رُفع {len(items)} ملف إلى {repo}@{target} (commit {commit[:7]})."
    if PUSH_MODE == "pr":
        try:
            pr = _gh("POST", f"/repos/{repo}/pulls", {
                "title": f"workshop: {task_note}", "head": target, "base": branch, "draft": True,
                "body": "Created by the workshop sandbox. Review before merging."})
            msg += f"\nPull request: {pr.get('html_url')}"
        except urllib.error.HTTPError as exc:
            if exc.code != 422:
                raise
            msg += "\nPull request already exists for this branch."
    return msg


def run_job(job) -> tuple[int, str]:
    repo = (job.get("github_repo") or "").strip()
    if repo and not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        return 1, "invalid github repo name"
    use_repo = bool(repo)
    if use_repo and not GITHUB_TOKEN:
        return 1, "GITHUB_TOKEN is not set on sandbox-bridge; cannot clone the connected repo."
    branch = (job.get("github_branch") or "").strip()
    if branch and not re.fullmatch(r"[A-Za-z0-9_./-]+", branch):
        return 1, "invalid branch name"
    sid = _sandbox("/sessions", {})["id"]
    try:
        if use_repo:
            _clone(sid, repo, branch)
        _sandbox(f"/sessions/{sid}/file?path={SCRIPT_NAME}", method="PUT",
                 raw=(job.get("script") or "").encode("utf-8"))
        res = _exec(sid, f"python3 {SCRIPT_NAME}", RUN_TIMEOUT)
        if res.get("timed_out"):
            return 124, f"Timed out after {RUN_TIMEOUT}s."[:MAX_OUTPUT]
        out = (res.get("stdout") or "") + (res.get("stderr") or "")
        code = int(res.get("exit_code") or 0)
        if code == 0 and use_repo:
            note = _push_changes(sid, repo, branch, job.get("task_id", "")[:8])
            out = f"{out}\n--- GitHub ---\n{note}"
        return code, out[:MAX_OUTPUT]
    finally:
        try:
            _sandbox(f"/sessions/{sid}", method="DELETE")
        except OSError:
            pass


def main() -> int:
    if not (WORKER_URL and WORKER_TOKEN and SANDBOX_URL):
        print("WORKER_URL, WORKER_TOKEN and SANDBOX_URL are required.", file=sys.stderr)
        return 2
    print(f"bridge {WORKER_ID}: {WORKER_URL} -> {SANDBOX_URL}", flush=True)
    while True:
        try:
            job = (_worker("/api/worker/sandbox/claim", {"worker_id": WORKER_ID}) or {}).get("job")
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 503):
                print(f"workshop rejected the bridge (HTTP {exc.code}); stopping.", file=sys.stderr)
                return 2
            time.sleep(POLL_INTERVAL)
            continue
        except (OSError, TimeoutError):
            time.sleep(POLL_INTERVAL)
            continue
        if not job:
            time.sleep(POLL_INTERVAL)
            continue
        jid = job["id"]
        print(f"claimed job {jid}", flush=True)
        try:
            code, output = run_job(job)
            body = {"job_id": jid, "exit_code": code, "worker_id": WORKER_ID,
                    "output": output if code == 0 else None,
                    "error": None if code == 0 else f"exit code {code}: {output[-500:]}"}
        except Exception as exc:  # noqa: BLE001
            body = {"job_id": jid, "exit_code": 1, "worker_id": WORKER_ID,
                    "error": f"bridge error: {type(exc).__name__}: {str(exc)[:300]}"}
        try:
            _worker("/api/worker/sandbox/result", body)
            print(f"job {jid} done (exit {body['exit_code']})", flush=True)
        except OSError as exc:
            print(f"failed to report job {jid}: {exc}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
