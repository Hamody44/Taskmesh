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
SANDBOX_URL = (os.getenv("SANDBOX_URL") or "").strip()
if SANDBOX_URL and not SANDBOX_URL.startswith(("http://", "https://")):
    SANDBOX_URL = "https://" + SANDBOX_URL
SANDBOX_URL = SANDBOX_URL.rstrip("/")
SANDBOX_TOKEN = os.getenv("SANDBOX_TOKEN") or ""
POLL_INTERVAL = float(os.getenv("SANDBOX_POLL_INTERVAL", "5"))
PROGRESS_POLL = float(os.getenv("SANDBOX_PROGRESS_POLL", "1.5"))
POLL_GRACE_SECONDS = float(os.getenv("SANDBOX_POLL_GRACE_SECONDS", "120"))
RUN_TIMEOUT = int(float(os.getenv("SANDBOX_RUN_TIMEOUT", "300")))
MAX_OUTPUT = int(os.getenv("SANDBOX_MAX_OUTPUT", "100000"))
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN") or ""
PUSH_MODE = (os.getenv("SANDBOX_PUSH_MODE") or "pr").lower()  # "pr" (default) or "direct"
MAX_PUSH_BYTES = int(os.getenv("SANDBOX_MAX_PUSH_BYTES", str(50 * 1024 * 1024)))
SCRIPT_NAME = ".sandbox_script.py"
WORKER_ID = os.getenv("WORKER_ID") or f"bridge-{os.getpid()}"
FILE_EXTS = (".py", ".gd", ".blend", ".png", ".jpg", ".jpeg", ".zip", ".txt", ".md")
MAX_FILE_BYTES = int(os.getenv("SANDBOX_MAX_FILE_BYTES", str(10 * 1024 * 1024)))
MAX_FILES = int(os.getenv("SANDBOX_MAX_FILES", "20"))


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


def _start_async(sid, timeout):
    """Start the script with ai-sandbox's async execution; returns the exec_id
    or None when the async path is unavailable (older service, rejected
    request) so the caller can fall back to the synchronous call."""
    try:
        result = _sandbox(
            f"/sessions/{sid}/exec",
            {"command": f"python3 {SCRIPT_NAME}", "timeout": timeout, "async": True},
            timeout=30,
        )
    except (urllib.error.HTTPError, OSError, TimeoutError):
        return None
    exec_id = (result or {}).get("exec_id")
    return exec_id if isinstance(exec_id, str) and exec_id else None


def _poll_exec(sid, exec_id):
    try:
        return _call(SANDBOX_URL, f"/sessions/{sid}/exec/{exec_id}",
                     method="GET", timeout=30)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            # stale execution: ai-sandbox no longer knows it (restart, sweep)
            return {"done": True, "lost": True}
        raise


def _report_progress(job_id, chunk):
    """Best-effort progress report; a failed report never stops the run."""
    try:
        _worker("/api/worker/sandbox/progress",
                {"job_id": job_id, "output": chunk[-8000:], "worker_id": WORKER_ID})
    except (urllib.error.HTTPError, OSError, TimeoutError):
        pass


def _collect_files(sid, job_id):
    """Upload the run's output files to the workshop after a successful run.
    Best-effort: a failed listing or upload never fails the job."""
    try:
        listing = _sandbox(f"/sessions/{sid}/files", method="GET")
    except (urllib.error.HTTPError, OSError, TimeoutError) as exc:
        print(f"file listing failed: {exc}", file=sys.stderr, flush=True)
        return
    uploaded = 0
    for entry in listing.get("files") or []:
        rel = str(entry.get("path") or "")
        size = int(entry.get("size") or 0)
        name = rel.rsplit("/", 1)[-1]
        ext = os.path.splitext(name)[1].lower()
        if (uploaded >= MAX_FILES or size > MAX_FILE_BYTES or not name
                or name.startswith(".") or rel.startswith(".git/")
                or "/.git/" in f"/{rel}" or ext not in FILE_EXTS):
            continue
        try:
            data = _sandbox_raw(f"/sessions/{sid}/file?path={urllib.parse.quote(rel)}")
            _worker("/api/worker/sandbox/files",
                    {"job_id": job_id, "filename": name,
                     "content_b64": base64.b64encode(data).decode("ascii"),
                     "worker_id": WORKER_ID})
            uploaded += 1
        except (urllib.error.HTTPError, OSError, TimeoutError) as exc:
            print(f"file upload failed for {name}: {exc}", file=sys.stderr, flush=True)


def _run_script(sid, job_id, timeout):
    """Run the script streaming progress. Uses ai-sandbox's async execution
    with partial-output polling; falls back to the synchronous call when the
    async path is unavailable. Returns the exec result dict."""
    exec_id = _start_async(sid, timeout)
    if not exec_id:
        return _exec(sid, f"python3 {SCRIPT_NAME}", timeout)
    stdout = stderr = ""
    sent_signature = None
    failing_since = None
    deadline = time.monotonic() + timeout + 30
    while True:
        if time.monotonic() > deadline:
            return {"exit_code": None, "timed_out": True, "stdout": stdout, "stderr": stderr}
        try:
            state = _poll_exec(sid, exec_id)
        except (OSError, TimeoutError):
            if failing_since is None:
                failing_since = time.monotonic()
            elif time.monotonic() - failing_since >= POLL_GRACE_SECONDS:
                return {"exit_code": 1, "timed_out": False, "stdout": stdout,
                        "stderr": "sandbox lost the execution (network errors while polling)"}
            time.sleep(max(0.2, PROGRESS_POLL))
            continue
        failing_since = None
        if state.get("lost"):
            return {"exit_code": 1, "timed_out": False, "stdout": "",
                    "stderr": "sandbox lost the execution (service restart or sweep)"}
        stdout = state.get("stdout") or ""
        stderr = state.get("stderr") or ""
        combined = (stdout + "\n" + stderr).strip()
        signature = (len(stdout), len(stderr), combined[-200:])
        if combined and signature != sent_signature:
            sent_signature = signature
            _report_progress(job_id, combined)
        if state.get("done"):
            return {"exit_code": state.get("exit_code"),
                    "timed_out": bool(state.get("timed_out")),
                    "stdout": stdout, "stderr": stderr}
        time.sleep(max(0.2, PROGRESS_POLL))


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
        res = _run_script(sid, str(job.get("id") or ""), RUN_TIMEOUT)
        if res.get("timed_out"):
            return 124, f"Timed out after {RUN_TIMEOUT}s."[:MAX_OUTPUT]
        out = (res.get("stdout") or "") + (res.get("stderr") or "")
        code = int(res.get("exit_code") or 0)
        if code == 0 and use_repo:
            note = _push_changes(sid, repo, branch, job.get("task_id", "")[:8])
            out = f"{out}\n--- GitHub ---\n{note}"
        if code == 0:
            _collect_files(sid, str(job.get("id") or ""))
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
                    "error": None if code == 0 else f"exit code {code}: {output[-1500:]}"}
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
