"""Remote sandbox worker for workshop.

Runs on any machine you control (a VPS, a free RDP, Google Cloud Shell, even
your own PC) and executes scripts produced by workshop's sandbox tasks. The
machine holds no secrets: it needs only the workshop URL and a shared worker
token (WORKER_TOKEN, the same value configured on the server).

Usage:

    WORKER_URL=https://cosmo-coins.site \
    WORKER_TOKEN=<the token> \
    python3 sandbox_worker.py

Optional environment variables:

    SANDBOX_POLL_INTERVAL   seconds between claim attempts (default 5)
    SANDBOX_RUN_TIMEOUT     max seconds per script (default 300)
    SANDBOX_MAX_OUTPUT      max captured output characters (default 100000)
    WORKER_ID               name reported to the server (default host+pid)

Security model:
- scripts run in a fresh temporary directory with a minimal environment (no
  API keys, tokens, or other server secrets are ever passed to them);
- the whole process group is killed on timeout;
- output is capped before it is sent back;
- nothing is written outside the temporary directory.

Requires only the Python standard library.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import json
import urllib.error
import urllib.request

WORKER_URL = (os.getenv("WORKER_URL") or "").rstrip("/")
WORKER_TOKEN = os.getenv("WORKER_TOKEN") or ""
POLL_INTERVAL = float(os.getenv("SANDBOX_POLL_INTERVAL", "5"))
RUN_TIMEOUT = float(os.getenv("SANDBOX_RUN_TIMEOUT", "300"))
MAX_OUTPUT = int(os.getenv("SANDBOX_MAX_OUTPUT", "100000"))
WORKER_ID = os.getenv("WORKER_ID") or f"{os.uname().nodename}-{os.getpid()}"


def _post(path: str, payload: dict) -> dict:
    request = urllib.request.Request(
        f"{WORKER_URL}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Worker-Token": WORKER_TOKEN},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def _run_script(script: str) -> tuple[int, str]:
    """Run the script in a clean temp dir; return (exit_code, output)."""
    with tempfile.TemporaryDirectory(prefix="workshop-sandbox-") as tmp:
        script_path = os.path.join(tmp, "script.py")
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(script)
        env = {
            "PATH": os.getenv("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": tmp,
            "LANG": os.getenv("LANG", "C.UTF-8"),
            "LC_ALL": os.getenv("LC_ALL", "C.UTF-8"),
            "PYTHONIOENCODING": "utf-8",
            "TMPDIR": tmp,
        }
        process = subprocess.Popen(
            [sys.executable, script_path],
            cwd=tmp,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            start_new_session=True,
        )
        try:
            stdout, _ = process.communicate(timeout=RUN_TIMEOUT)
            return process.returncode, (stdout or "")[:MAX_OUTPUT]
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                process.kill()
            process.wait(timeout=10)
            return 124, f"انتهت المهلة بعد {RUN_TIMEOUT:.0f} ثانية وأُوقِف السكربت."[:MAX_OUTPUT]


def main() -> int:
    if not WORKER_URL or not WORKER_TOKEN:
        print("WORKER_URL and WORKER_TOKEN are required.", file=sys.stderr)
        return 2
    print(f"workshop sandbox worker {WORKER_ID} -> {WORKER_URL}")
    while True:
        try:
            body = _post("/api/worker/sandbox/claim", {"worker_id": WORKER_ID})
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 503):
                print(f"server rejected the worker (HTTP {exc.code}); stopping.", file=sys.stderr)
                return 2
            time.sleep(POLL_INTERVAL)
            continue
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            time.sleep(POLL_INTERVAL)
            continue

        job = (body or {}).get("job")
        if not job:
            time.sleep(POLL_INTERVAL)
            continue

        job_id = job["id"]
        print(f"claimed job {job_id} (task {job.get('task_id')})")
        try:
            exit_code, output = _run_script(job.get("script") or "")
        except Exception as exc:  # noqa: BLE001 - report anything, never crash the loop
            try:
                _post("/api/worker/sandbox/result", {
                    "job_id": job_id,
                    "exit_code": 1,
                    "error": f"worker crash: {type(exc).__name__}",
                    "worker_id": WORKER_ID,
                })
            except OSError:
                pass
            continue
        try:
            _post("/api/worker/sandbox/result", {
                "job_id": job_id,
                "exit_code": exit_code,
                "output": output if exit_code == 0 else None,
                "error": None if exit_code == 0 else f"exit code {exit_code}",
                "worker_id": WORKER_ID,
            })
            print(f"job {job_id} finished with exit code {exit_code}")
        except OSError as exc:
            print(f"failed to report job {job_id}: {exc}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
