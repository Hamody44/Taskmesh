"""Bridge between workshop and the ai-sandbox service.

Behaves like sandbox_worker.py (claims script jobs from workshop and reports
results) but executes each script inside ai-sandbox (bubblewrap) over HTTP
instead of on the local machine. Standard library only.

Environment:
    WORKER_URL, WORKER_TOKEN   workshop-web URL and its WORKER_TOKEN
    SANDBOX_URL, SANDBOX_TOKEN ai-sandbox URL and its API_TOKEN (optional)
    SANDBOX_POLL_INTERVAL (5), SANDBOX_RUN_TIMEOUT (300), SANDBOX_MAX_OUTPUT (100000)
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

WORKER_URL = (os.getenv("WORKER_URL") or "").rstrip("/")
WORKER_TOKEN = os.getenv("WORKER_TOKEN") or ""
SANDBOX_URL = (os.getenv("SANDBOX_URL") or "").rstrip("/")
SANDBOX_TOKEN = os.getenv("SANDBOX_TOKEN") or ""
POLL_INTERVAL = float(os.getenv("SANDBOX_POLL_INTERVAL", "5"))
RUN_TIMEOUT = int(float(os.getenv("SANDBOX_RUN_TIMEOUT", "300")))
MAX_OUTPUT = int(os.getenv("SANDBOX_MAX_OUTPUT", "100000"))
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


def run_script(script: str) -> tuple[int, str]:
    sid = _sandbox("/sessions", {})["id"]
    try:
        _sandbox(f"/sessions/{sid}/file?path=script.py", method="PUT", raw=script.encode("utf-8"))
        res = _sandbox(
            f"/sessions/{sid}/exec",
            {"command": "python3 script.py", "timeout": RUN_TIMEOUT},
            timeout=RUN_TIMEOUT + 30,
        )
        if res.get("timed_out"):
            return 124, f"Timed out after {RUN_TIMEOUT}s."[:MAX_OUTPUT]
        out = (res.get("stdout") or "") + (res.get("stderr") or "")
        return int(res.get("exit_code") or 0), out[:MAX_OUTPUT]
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
            code, output = run_script(job.get("script") or "")
            body = {"job_id": jid, "exit_code": code, "worker_id": WORKER_ID,
                    "output": output if code == 0 else None,
                    "error": None if code == 0 else f"exit code {code}: {output[-1500:]}"}
        except Exception as exc:  # noqa: BLE001
            body = {"job_id": jid, "exit_code": 1, "worker_id": WORKER_ID,
                    "error": f"bridge error: {type(exc).__name__}"}
        try:
            _worker("/api/worker/sandbox/result", body)
            print(f"job {jid} done (exit {body['exit_code']})", flush=True)
        except OSError as exc:
            print(f"failed to report job {jid}: {exc}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
