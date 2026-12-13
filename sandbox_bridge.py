"""Bridge between workshop and the ai-sandbox service.

Behaves like sandbox_worker.py (claims script jobs from workshop and reports
results) but executes each script inside ai-sandbox (bubblewrap) over HTTP
instead of on the local machine. Standard library only.

Environment:
    WORKER_URL, WORKER_TOKEN   workshop-web URL and its WORKER_TOKEN
    SANDBOX_URL, SANDBOX_TOKEN ai-sandbox URL (Railway private networking when
                               both services share a project: use the private
                               domain) and its API_TOKEN (optional)
    GITHUB_TOKEN               token with Contents + Pull requests write (repo tasks)
    SANDBOX_PUSH_MODE          "pr" (default: push to workshop/<task> + open a draft PR)
                               or "direct" (commit straight to the chosen branch)
    HTTP_METRICS               "1" (default) logs one line per request
    SANDBOX_POLL_INTERVAL (5), SANDBOX_RUN_TIMEOUT (300), SANDBOX_MAX_OUTPUT (100000)
"""
from __future__ import annotations

import base64
import http.client
import io
import json
import os
import re
import signal
import socket
import sys
import threading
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
PROGRESS_POLL = float(os.getenv("SANDBOX_PROGRESS_POLL", "2"))
POLL_GRACE_SECONDS = float(os.getenv("SANDBOX_POLL_GRACE_SECONDS", "120"))
RUN_TIMEOUT = int(float(os.getenv("SANDBOX_RUN_TIMEOUT", "300")))
MAX_OUTPUT = int(os.getenv("SANDBOX_MAX_OUTPUT", "100000"))
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN") or ""
PUSH_MODE = (os.getenv("SANDBOX_PUSH_MODE") or "pr").lower()  # "pr" (default) or "direct"
MAX_PUSH_BYTES = int(os.getenv("SANDBOX_MAX_PUSH_BYTES", str(50 * 1024 * 1024)))
SCRIPT_NAME = ".sandbox_script.py"
WORKER_ID = os.getenv("WORKER_ID") or f"bridge-{os.getpid()}"
FILE_EXTS = (".py", ".gd", ".blend", ".png", ".jpg", ".jpeg", ".zip", ".txt", ".md")
MAX_FILE_BYTES = int(os.getenv("SANDBOX_MAX_FILE_BYTES", str(5 * 1024 * 1024)))
MAX_FILES = int(os.getenv("SANDBOX_MAX_FILES", "10"))
HTTP_METRICS = (os.getenv("HTTP_METRICS", "1") != "0")
CONNECT_TIMEOUT = float(os.getenv("SANDBOX_CONNECT_TIMEOUT", "10"))
HEALTH_INTERVAL = float(os.getenv("SANDBOX_HEALTH_CHECK_SECONDS", "45"))
HEARTBEAT_SECONDS = float(os.getenv("SANDBOX_HEARTBEAT_SECONDS", "30"))
DEADLINE_SLACK = float(os.getenv("SANDBOX_DEADLINE_SLACK", "30"))

# Last known state of ai-sandbox (from /health), used to skip claiming
# while the sandbox is known to be down and to feed the heartbeat.
SANDBOX_HEALTH = {"ok": None, "latency_ms": None, "last_check": 0.0,
                  "error": None, "active": None, "queued": None,
                  "max_concurrent": None, "mode": None}

# The execution currently run by this bridge (for shutdown cancellation).
CURRENT_EXEC = {"sid": None, "exec_id": None, "job_id": None}
SHUTDOWN = threading.Event()

_IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "DELETE", "OPTIONS"})


def _log_metric(target, method, path, status=None, duration_ms=None, retries=0,
                category=None):
    """One compact line per request. Never logs bodies, tokens, or queries
    that could carry credentials (paths only, no Authorization headers)."""
    if not HTTP_METRICS:
        return
    parts = [f"http {method} {target} {path}", f"status={status if status is not None else '-'}"]
    if duration_ms is not None:
        parts.append(f"{duration_ms}ms")
    if retries:
        parts.append(f"retries={retries}")
    if category:
        parts.append(f"category={category}")
    print(" ".join(parts), flush=True)


def _error(exc) -> str:
    """Failure category for metrics; never includes exception payloads that
    could carry URLs with credentials."""
    if isinstance(exc, http.client.HTTPException):
        return "http_protocol"
    if isinstance(exc, socket.timeout):
        return "timeout"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, urllib.error.HTTPError):
        return f"http_{exc.code}"
    if isinstance(exc, OSError):
        return "network"
    return "unknown"


class HttpClient:
    """Keep-alive HTTP client for one origin (http or https).

    Reuses one TCP connection across requests. Reconnects once on
    connection-level failures. Retry safety: a failure while *connecting*
    can never have reached the server, so one retry is always safe; a
    failure while sending or reading is retried only for idempotent
    methods (GET/HEAD/DELETE) — a POST/PUT may have been processed and is
    never resent blindly."""

    def __init__(self, base, target="sandbox"):
        self.target = target
        parsed = urllib.parse.urlsplit(base)
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"unsupported scheme: {parsed.scheme!r}")
        self.https = parsed.scheme == "https"
        self.host = parsed.hostname or ""
        self.port = parsed.port or (443 if self.https else 80)
        self._conn: http.client.HTTPConnection | None = None

    def _new_connection(self, timeout):
        if self.https:
            return http.client.HTTPSConnection(self.host, self.port, timeout=CONNECT_TIMEOUT)
        return http.client.HTTPConnection(self.host, self.port, timeout=CONNECT_TIMEOUT)

    def _drop(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except OSError:
                pass
            self._conn = None

    def request(self, method, path, body=None, headers=None, timeout=60):
        """Returns (status, body_bytes); raises urllib.error.HTTPError for
        HTTP >= 400 and the original OSError/TimeoutError for network
        failures, preserving the previous urllib error handling."""
        hdrs = {"Connection": "Keep-Alive"}
        hdrs.update(headers or {})
        last: Exception | None = None
        for attempt in (0, 1):
            try:
                if self._conn is None:
                    self._conn = self._new_connection(timeout)
                self._conn.timeout = timeout
                if self._conn.sock is not None:
                    self._conn.sock.settimeout(timeout)
                t0 = time.monotonic()
                self._conn.request(method, path, body=body, headers=hdrs)
                resp = self._conn.getresponse()
                data = resp.read()
                duration = int((time.monotonic() - t0) * 1000)
                if resp.will_close:
                    self._drop()
                _log_metric(self.target, method, path.split("?")[0], resp.status,
                            duration, attempt)
                if resp.status >= 400:
                    raise urllib.error.HTTPError(
                        f"{self.host}{path}", resp.status, resp.reason,
                        resp.headers, io.BytesIO(data))
                return resp.status, data
            except (http.client.HTTPException, OSError, TimeoutError) as exc:
                self._drop()
                last = exc
                retried = attempt + 1
                category = _error(exc)
                if method not in _IDEMPOTENT_METHODS:
                    _log_metric(self.target, method, path.split("?")[0], None,
                                None, 0, category)
                    raise
                if attempt == 0:
                    _log_metric(self.target, method, path.split("?")[0], None,
                                None, 1, category)
                    continue
                _log_metric(self.target, method, path.split("?")[0], None,
                            None, retried, category)
                raise
        raise last  # pragma: no cover - loop always returns or raises


_CLIENTS: dict[str, HttpClient] = {}


def _client_for(base, default_target):
    """One pooled client per origin; a changed base URL (tests, config) gets
    its own client instead of leaking the old connection."""
    client = _CLIENTS.get(base)
    if client is None:
        client = _CLIENTS[base] = HttpClient(base, default_target)
    return client


def _json_headers(extra=None):
    return {"Content-Type": "application/json", **(extra or {})}


def _call(base, path, payload=None, headers=None, method=None, raw=None, timeout=60):
    """Compatibility wrapper: same behavior as the old urllib implementation,
    now served by the keep-alive HttpClient pool."""
    client = _client_for(base, "sandbox" if base == SANDBOX_URL else "worker")
    if raw is not None:
        body, hdrs = raw, dict(headers or {})
    else:
        body = json.dumps(payload).encode() if payload is not None else None
        hdrs = _json_headers(headers)
    _, data = client.request(method or ("POST" if body is not None else "GET"),
                             path, body, hdrs, timeout)
    return json.loads(data.decode() or "{}")


def _worker(path, payload):
    _, data = _client_for(WORKER_URL, "worker").request(
        "POST", path, json.dumps(payload).encode(),
        _json_headers({"X-Worker-Token": WORKER_TOKEN}), 60)
    return json.loads(data.decode() or "{}")


def _sandbox(path, payload=None, method="POST", raw=None, timeout=60):
    headers = {"Authorization": f"Bearer {SANDBOX_TOKEN}"} if SANDBOX_TOKEN else {}
    return _call(SANDBOX_URL, path, payload, headers, method, raw, timeout)


def _sandbox_raw(path, timeout=120):
    headers = {"Authorization": f"Bearer {SANDBOX_TOKEN}"} if SANDBOX_TOKEN else {}
    _, data = _client_for(SANDBOX_URL, "sandbox").request("GET", path, None, headers, timeout)
    return data


def check_sandbox_health(force=False):
    """Refresh SANDBOX_HEALTH from ai-sandbox's /health at most once per
    HEALTH_INTERVAL seconds. Returns True/False/None (never checked)."""
    if not force and time.monotonic() - SANDBOX_HEALTH["last_check"] < HEALTH_INTERVAL:
        return SANDBOX_HEALTH["ok"]
    t0 = time.monotonic()
    try:
        health = _sandbox("/health", method="GET", timeout=10) or {}
        SANDBOX_HEALTH.update(
            ok=True, latency_ms=int((time.monotonic() - t0) * 1000),
            last_check=time.monotonic(), error=None,
            active=health.get("active"), queued=health.get("queued"),
            max_concurrent=health.get("max_concurrent"), mode=health.get("mode"))
    except (urllib.error.HTTPError, OSError, TimeoutError) as exc:
        SANDBOX_HEALTH.update(ok=False, latency_ms=None, last_check=time.monotonic(),
                              error=type(exc).__name__)
    return SANDBOX_HEALTH["ok"]


def _exec(sid, command, timeout, env=None):
    return _sandbox(
        f"/sessions/{sid}/exec",
        {"command": command, "timeout": timeout, "env": env or {}},
        timeout=timeout + 30,
    )


def _start_async(sid, timeout, request_id):
    """Start the script with ai-sandbox's async execution. request_id makes
    the call idempotent: a lost response can be retried once without risking
    a second process (ai-sandbox returns the existing exec_id). Returns the
    exec_id or None when the async path is unavailable (older service,
    rejected request) so the caller can fall back to the synchronous call."""
    payload = {"command": f"python3 {SCRIPT_NAME}", "timeout": timeout, "async": True,
               "request_id": request_id}
    for attempt in (0, 1):
        try:
            result = _sandbox(f"/sessions/{sid}/exec", payload, timeout=30)
            break
        except (urllib.error.HTTPError, OSError, TimeoutError):
            if attempt == 0:
                time.sleep(0.5)
                continue
            return None
    exec_id = (result or {}).get("exec_id")
    return exec_id if isinstance(exec_id, str) and exec_id else None


def _cancel_exec(sid, exec_id):
    """Best-effort cancellation of a live execution (kills the whole process
    group on ai-sandbox). Never raises."""
    try:
        _sandbox(f"/sessions/{sid}/exec/{exec_id}", method="DELETE", timeout=15)
        return True
    except (urllib.error.HTTPError, OSError, TimeoutError):
        return False


def _poll_exec(sid, exec_id):
    try:
        return _call(SANDBOX_URL, f"/sessions/{sid}/exec/{exec_id}",
                     method="GET", timeout=30)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            # stale execution: ai-sandbox no longer knows it (restart, sweep)
            return {"done": True, "lost": True}
        raise


def _report_progress(job_id, chunk, seq):
    """Best-effort progress report; a failed report never stops the run.
    Returns "ok", "cancelled" (the workshop no longer knows the job — the
    user cancelled it) or "error"."""
    try:
        _worker("/api/worker/sandbox/progress",
                {"job_id": job_id, "output": chunk[-8000:], "worker_id": WORKER_ID,
                 "seq": seq, "key": f"{job_id}-{seq}"})
        return "ok"
    except urllib.error.HTTPError as exc:
        return "cancelled" if exc.code == 404 else "error"
    except (OSError, TimeoutError):
        return "error"


def _next_poll_interval(elapsed, unchanged_streak):
    """Adaptive polling: fast in the first seconds, the configured interval
    during normal execution, backed off while the output is unchanged."""
    if elapsed < 10:
        return min(1.0, PROGRESS_POLL)
    if unchanged_streak >= 2:
        return max(PROGRESS_POLL, 4.0)
    return PROGRESS_POLL


TEMP_SUFFIXES = ("~", ".tmp", ".part", ".crdownload", ".swp", ".bak")


def _multipart_body(job_id, files):
    """multipart/form-data body for the batch upload endpoint."""
    boundary = "workshop" + os.urandom(8).hex()
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="job_id"\r\n\r\n{job_id}\r\n'.encode()]
    for name, data in files:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return boundary, b"".join(parts)


def _collect_files(sid, job_id):
    """Upload the run's output files to the workshop after a successful run.
    Best-effort: a failed listing or upload never fails the job. Returns
    (uploaded_count, failed_names) so the caller can warn in the result."""
    try:
        listing = _sandbox(f"/sessions/{sid}/files", method="GET")
    except (urllib.error.HTTPError, OSError, TimeoutError) as exc:
        print(f"file listing failed: {exc}", file=sys.stderr, flush=True)
        return 0, []
    picked = []
    for entry in listing.get("files") or []:
        rel = str(entry.get("path") or "")
        size = int(entry.get("size") or 0)
        name = rel.rsplit("/", 1)[-1]
        ext = os.path.splitext(name)[1].lower()
        if (uploaded_guard(len(picked)) or size > MAX_FILE_BYTES or not name
                or name.startswith(".") or rel.startswith(".git/")
                or "/.git/" in f"/{rel}" or ext not in FILE_EXTS
                or name.endswith(TEMP_SUFFIXES)):
            continue
        try:
            data = _sandbox_raw(f"/sessions/{sid}/file?path={urllib.parse.quote(rel)}")
            picked.append((name, data[:MAX_FILE_BYTES]))
        except (urllib.error.HTTPError, OSError, TimeoutError) as exc:
            print(f"file download failed for {name}: {exc}", file=sys.stderr, flush=True)
    if not picked:
        return 0, []
    failed = []
    boundary, body = _multipart_body(job_id, picked)
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}",
               "X-Worker-Token": WORKER_TOKEN}
    for attempt in (0, 1):  # same-name replace makes this idempotent
        try:
            _client_for(WORKER_URL, "worker").request(
                "POST", "/api/worker/sandbox/files/batch", body, headers, 120)
            return len(picked), []
        except (urllib.error.HTTPError, OSError, TimeoutError) as exc:
            if attempt == 0:
                continue
            print(f"batch upload failed: {exc}", file=sys.stderr, flush=True)
    for name, data in picked:
        try:
            _worker("/api/worker/sandbox/files",
                    {"job_id": job_id, "filename": name,
                     "content_b64": base64.b64encode(data).decode("ascii"),
                     "worker_id": WORKER_ID})
        except (urllib.error.HTTPError, OSError, TimeoutError) as exc:
            print(f"file upload failed for {name}: {exc}", file=sys.stderr, flush=True)
            failed.append(name)
    return len(picked) - len(failed), failed


def uploaded_guard(count):
    return count >= MAX_FILES


def _run_script(sid, job_id, timeout, attempt=1):
    """Run the script streaming progress. Uses ai-sandbox's idempotent async
    execution with partial-output polling; falls back to the synchronous call
    when the async path is unavailable. Returns the exec result dict with an
    optional "cancelled" flag when the workshop no longer tracks the job."""
    request_id = f"{job_id}-{max(1, attempt)}"
    exec_id = _start_async(sid, timeout, request_id)
    if not exec_id:
        return _exec(sid, f"python3 {SCRIPT_NAME}", timeout)
    CURRENT_EXEC.update(sid=sid, exec_id=exec_id, job_id=job_id)
    stdout = stderr = ""
    sent_signature = None
    seq = 0
    unchanged_streak = 0
    started = time.monotonic()
    failing_since = None
    deadline = started + timeout + DEADLINE_SLACK
    try:
        while True:
            if SHUTDOWN.is_set():
                return {"exit_code": 1, "timed_out": False, "stdout": stdout,
                        "stderr": "bridge is shutting down", "cancelled": True}
            if time.monotonic() > deadline:
                _cancel_exec(sid, exec_id)
                return {"exit_code": None, "timed_out": True, "stdout": stdout, "stderr": stderr}
            try:
                state = _poll_exec(sid, exec_id)
            except (OSError, TimeoutError):
                if failing_since is None:
                    failing_since = time.monotonic()
                elif time.monotonic() - failing_since >= POLL_GRACE_SECONDS:
                    _cancel_exec(sid, exec_id)
                    return {"exit_code": 1, "timed_out": False, "stdout": stdout,
                            "stderr": "sandbox lost the execution (network errors while polling)"}
                time.sleep(max(0.2, _next_poll_interval(time.monotonic() - started, unchanged_streak)))
                continue
            failing_since = None
            if state.get("lost"):
                return {"exit_code": 1, "timed_out": False, "stdout": "",
                        "stderr": "sandbox lost the execution (service restart or sweep)"}
            stdout = state.get("stdout") or ""
            stderr = state.get("stderr") or ""
            combined = (stdout + "\n" + stderr).strip()
            signature = (len(stdout), len(stderr), combined[-200:])
            if state.get("done"):
                seq += 1
                _report_progress(job_id, combined, seq)
                return {"exit_code": state.get("exit_code"),
                        "timed_out": bool(state.get("timed_out")),
                        "stdout": stdout, "stderr": stderr}
            if combined and signature != sent_signature:
                sent_signature = signature
                unchanged_streak = 0
                seq += 1
                if _report_progress(job_id, combined, seq) == "cancelled":
                    _cancel_exec(sid, exec_id)
                    return {"exit_code": 1, "timed_out": False, "stdout": stdout,
                            "stderr": "أُلغيت المهمة", "cancelled": True}
            else:
                unchanged_streak += 1
            time.sleep(max(0.2, _next_poll_interval(time.monotonic() - started, unchanged_streak)))
    finally:
        CURRENT_EXEC.update(sid=None, exec_id=None, job_id=None)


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
        res = _run_script(sid, str(job.get("id") or ""), RUN_TIMEOUT,
                          attempt=max(1, int(job.get("attempt_count") or 1)))
        if res.get("timed_out"):
            return 124, f"Timed out after {RUN_TIMEOUT}s."[:MAX_OUTPUT]
        out = (res.get("stdout") or "") + (res.get("stderr") or "")
        code = int(res.get("exit_code") or 0)
        if code == 0 and use_repo:
            note = _push_changes(sid, repo, branch, job.get("task_id", "")[:8])
            out = f"{out}\n--- GitHub ---\n{note}"
        if code == 0:
            _, failed_files = _collect_files(sid, str(job.get("id") or ""))
            if failed_files:
                out += ("\n--- ملاحظة --- تعذّر رفع بعض ملفات النتيجة: "
                        + ", ".join(failed_files[:5]))
        return code, out[:MAX_OUTPUT]
    finally:
        try:
            _sandbox(f"/sessions/{sid}", method="DELETE")
        except OSError:
            pass


def _startup_report() -> bool:
    """Print one diagnostic line about the ai-sandbox connection: host
    (never the token), private-networking detection, connection result,
    latency, and the /health summary. Non-fatal when unreachable."""
    host = urllib.parse.urlsplit(SANDBOX_URL).hostname or ""
    private = bool(host.endswith((".railway.internal", ".internal"))
                   or re.match(r"^(10\.|172\.(1[6-9]|2\d|3[01])\.|192\.168\.)", host))
    t0 = time.monotonic()
    try:
        health = _sandbox("/health", method="GET", timeout=10)
        print(json.dumps({
            "diagnostic": "sandbox", "host": host, "private_network": private,
            "connected": True, "latency_ms": int((time.monotonic() - t0) * 1000),
            "mode": health.get("mode"), "active": health.get("active"),
            "max_concurrent": health.get("max_concurrent"), "user": health.get("user"),
        }), flush=True)
        return True
    except (urllib.error.HTTPError, OSError, TimeoutError) as exc:
        print(json.dumps({
            "diagnostic": "sandbox", "host": host, "private_network": private,
            "connected": False, "error": type(exc).__name__,
        }), flush=True)
        return False


def _heartbeat_loop():
    """Periodically tell the workshop this bridge is alive and how the
    sandbox looks; one AppState row is overwritten every time."""
    while not SHUTDOWN.wait(HEARTBEAT_SECONDS):
        try:
            _worker("/api/worker/sandbox/heartbeat", {
                "worker_id": WORKER_ID,
                "active_jobs": 1 if CURRENT_EXEC["job_id"] else 0,
                "sandbox_active": SANDBOX_HEALTH.get("active"),
                "sandbox_queued": SANDBOX_HEALTH.get("queued"),
                "sandbox_mode": SANDBOX_HEALTH.get("mode"),
                "sandbox_ok": SANDBOX_HEALTH.get("ok"),
                "last_latency_ms": SANDBOX_HEALTH.get("latency_ms"),
                "sandbox_max_concurrent": SANDBOX_HEALTH.get("max_concurrent"),
            })
        except (urllib.error.HTTPError, OSError, TimeoutError):
            pass


def _handle_signal(signum, frame):
    SHUTDOWN.set()
    sid, exec_id = CURRENT_EXEC.get("sid"), CURRENT_EXEC.get("exec_id")
    if sid and exec_id:
        _cancel_exec(sid, exec_id)


def main() -> int:
    if not (WORKER_URL and WORKER_TOKEN and SANDBOX_URL):
        print("WORKER_URL, WORKER_TOKEN and SANDBOX_URL are required.", file=sys.stderr)
        return 2
    print(f"bridge {WORKER_ID}: {WORKER_URL} -> {SANDBOX_URL}", flush=True)
    _startup_report()
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    threading.Thread(target=_heartbeat_loop, daemon=True).start()
    while not SHUTDOWN.is_set():
        check_sandbox_health()
        if SANDBOX_HEALTH["ok"] is False:
            print("sandbox unhealthy; waiting before claiming", flush=True)
            time.sleep(POLL_INTERVAL)
            continue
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
        result = {}

        def _run(job=job, result=result):
            try:
                result["value"] = run_job(job)
            except Exception as exc:  # noqa: BLE001
                result["value"] = (1, f"bridge error: {type(exc).__name__}: {str(exc)[:300]}")

        worker_thread = threading.Thread(target=_run, daemon=True)
        worker_thread.start()
        shutdown_cancelled = False
        while worker_thread.is_alive():
            worker_thread.join(0.5)
            if SHUTDOWN.is_set() and not shutdown_cancelled:
                shutdown_cancelled = True
                sid, exec_id = CURRENT_EXEC.get("sid"), CURRENT_EXEC.get("exec_id")
                if sid and exec_id:
                    _cancel_exec(sid, exec_id)
        if "value" not in result:
            body = {"job_id": jid, "exit_code": 1, "worker_id": WORKER_ID,
                    "error": "bridge is shutting down; the job lease will expire and be retried"}
        else:
            code, output = result["value"]
            body = {"job_id": jid, "exit_code": code, "worker_id": WORKER_ID,
                    "output": output if code == 0 else None,
                    "error": None if code == 0 else f"exit code {code}: {output[-1500:]}"}
        try:
            _worker("/api/worker/sandbox/result", body)
            print(f"job {jid} done (exit {body['exit_code']})", flush=True)
        except OSError as exc:
            print(f"failed to report job {jid}: {exc}", file=sys.stderr, flush=True)
    print("bridge stopped", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
