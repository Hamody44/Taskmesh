"""Codnex deployment bootstrap for the workshop application (personal use).

Place this file NEXT TO the application directory on the Codnex server (it is
not part of the replaceable source tree) and run it as the server's startup
command. It:

1. Downloads the workshop/full-replacement branch into ./workshop-source
   (replacing the previous source copy while preserving all persistent data).
2. Preserves and restores server-managed files from ./workshop-data:
   .env, workshop.db, google-drive-token.json, bin/cloudflared,
   frontend-dist. The real .env is copied back into workshop-source/.env and
   is never printed, never replaced by .env.example, and never committed.
3. Installs Python dependencies only. Node.js/npm/Vite are never required or
   invoked: the prebuilt frontend/dist (committed to the branch, or kept in
   workshop-data/frontend-dist) is served as-is. If no dist exists, the API
   still deploys and a clear warning is printed.
4. Starts the FastAPI web process (0.0.0.0:<PORT>, default 13279 — matching
   the Cloudflare Service URL http://localhost:13279), the background worker,
   and — only when CLOUDFLARE_TUNNEL_TOKEN is configured — the Cloudflare
   Tunnel (cloudflared tunnel --no-autoupdate run --token <TOKEN>, downloaded
   to workshop-data/bin/cloudflared when not installed).

Secret handling: CLOUDFLARE_TUNNEL_TOKEN and every other credential value is
redacted from all forwarded process output and never appears in logs,
commands that are printed, or exception text.

Cloudflare connectivity note: the environment may report QUIC/HTTP2 protocol
diagnostic warnings. Those are not origin problems; this bootstrap never
fails the application because of them. A genuinely terminated cloudflared
process is detected and restarted (bounded attempts).

Cloudflare Published Application configuration (set in the Cloudflare dash):
    Hostname:     cosmo-coins.site
    Service URL:  http://localhost:13279
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

REPO_URL = "https://github.com/Hamody44/Taskmesh.git"
BRANCH = "workshop/full-replacement"

BASE_DIR = Path(__file__).resolve().parent
SOURCE_DIR = BASE_DIR / "workshop-source"
DATA_DIR = BASE_DIR / "workshop-data"

DEFAULT_PORT = 13279
CLOUDFLARED_URL = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/"
    "cloudflared-linux-amd64"
)
CHILD_STOP_GRACE_SECONDS = 10.0
MONITOR_INTERVAL_SECONDS = 5.0
WORKER_MAX_RESTARTS = 5
TUNNEL_MAX_RESTARTS = 10
RESTART_DELAY_SECONDS = 5.0

_SECRET_KEY_MARKERS = ("SECRET", "TOKEN", "KEY", "PASSWORD", "CREDENTIAL")


def resolve_port(environ: dict[str, str] | None = None) -> int:
    """PORT wins, then CLOUDFLARE_ORIGIN_PORT, then the 13279 default."""
    env = os.environ if environ is None else environ
    raw = (env.get("PORT", "") or env.get("CLOUDFLARE_ORIGIN_PORT", "") or "").strip()
    try:
        return int(raw) if raw else DEFAULT_PORT
    except ValueError:
        return DEFAULT_PORT


def parse_env_file(text: str) -> dict[str, str]:
    """Parse KEY=VALUE lines; never prints anything."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    return values


def collect_secret_values(env: dict[str, str]) -> list[str]:
    """Values that must never appear in printed output."""
    return [
        value
        for key, value in env.items()
        if value and any(marker in key.upper() for marker in _SECRET_KEY_MARKERS)
    ]


def redact(text: str, secrets: list[str]) -> str:
    redacted = text
    for secret in secrets:
        redacted = redacted.replace(secret, "[redacted]")
    return redacted


def env_defaults(data_dir: Path) -> dict[str, str]:
    """Defaults for values neither Codnex nor .env provides.

    Codnex-exported and .env values always take precedence over these.
    """
    return {
        # Persistent SQLite database outside the replaceable source directory.
        "DATABASE_URL": f"sqlite:///{(data_dir / 'workshop.db').resolve()}",
        # Server-side Drive token storage outside the replaceable source.
        "GOOGLE_DRIVE_TOKEN_FILE": str((data_dir / "google-drive-token.json").resolve()),
        # Match the Cloudflare Service URL http://localhost:13279.
        "PORT": str(DEFAULT_PORT),
        # Apply database migrations at web startup (idempotent).
        "RUN_MIGRATIONS_ON_START": "1",
    }


def apply_environment(environ: dict[str, str]) -> list[str]:
    """Load .env values first (Codnex-exported variables win via setdefault),
    then platform-independent defaults. Returns the secret values for later
    redaction. Never prints any value."""
    env_file = DATA_DIR / ".env"
    if env_file.is_file():
        for key, value in parse_env_file(env_file.read_text(encoding="utf-8")).items():
            environ.setdefault(key, value)
    for key, value in env_defaults(DATA_DIR).items():
        environ.setdefault(key, value)
    return collect_secret_values(environ)


def prepare_persistent_frontend(environ: dict[str, str]) -> str | None:
    """Prefer a preserved workshop-data/frontend-dist when present."""
    persistent = DATA_DIR / "frontend-dist"
    if (persistent / "index.html").is_file():
        environ.setdefault("FRONTEND_DIST", str(persistent))
        return str(persistent)
    return None


def download_source() -> bool:
    """Clone the branch into a temp dir and swap it into workshop-source.

    Returns True when a fresh copy is in place; False when the download
    failed and an existing source copy is being reused. The persistent data
    directory is never touched."""
    tmp = Path(tempfile.mkdtemp(prefix="workshop-download-"))
    clone_dir = tmp / "src"
    try:
        subprocess.run(
            ["git", "clone", "--depth", "1", "--branch", BRANCH, REPO_URL, str(clone_dir)],
            check=True,
        )
    except (subprocess.CalledProcessError, OSError) as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        if SOURCE_DIR.is_dir():
            print(f"[bootstrap] source download failed ({type(exc).__name__}); "
                  "reusing the existing workshop-source copy.")
            return False
        raise SystemExit(
            "[bootstrap] source download failed and no existing workshop-source exists."
        ) from None

    old = BASE_DIR / "workshop-source.old"
    shutil.rmtree(old, ignore_errors=True)
    if SOURCE_DIR.is_dir():
        os.replace(SOURCE_DIR, old)
    os.replace(clone_dir, SOURCE_DIR)
    shutil.rmtree(old, ignore_errors=True)
    shutil.rmtree(tmp, ignore_errors=True)

    env_file = DATA_DIR / ".env"
    if env_file.is_file():
        shutil.copy2(env_file, SOURCE_DIR / ".env")
    return True


def install_python_dependencies() -> None:
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-r", "requirements.txt"],
        cwd=str(SOURCE_DIR),
        check=True,
    )


def ensure_frontend(environ: dict[str, str]) -> None:
    """Use the prebuilt frontend/dist; never Node.js, npm, or Vite."""
    dist = environ.get("FRONTEND_DIST") or str(SOURCE_DIR / "frontend" / "dist")
    if (Path(dist) / "index.html").is_file():
        print(f"[bootstrap] frontend found at {dist}")
        return
    print(
        "[bootstrap] WARNING: no prebuilt frontend/dist found. The API will run "
        "without the web UI. A prebuilt frontend/dist is required: build it with "
        "'cd frontend && npm ci && npm run build' on a machine with Node.js and "
        "commit it to the branch or place it in workshop-data/frontend-dist."
    )


def find_or_download_cloudflared(secrets: list[str]) -> str | None:
    existing = shutil.which("cloudflared")
    if existing:
        return existing
    target = DATA_DIR / "bin" / "cloudflared"
    if target.is_file() and os.access(target, os.X_OK):
        return str(target)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        print("[bootstrap] downloading cloudflared ...")
        tmp = target.with_suffix(".download")
        urllib.request.urlretrieve(CLOUDFLARED_URL, tmp)
        os.replace(tmp, target)
        target.chmod(0o755)
        return str(target)
    except OSError as exc:
        print(redact(
            f"[bootstrap] WARNING: cloudflared download failed ({exc}); "
            "continuing without the Cloudflare Tunnel.",
            secrets,
        ))
        return None


def build_tunnel_command(binary: str, token: str, protocol: str) -> list[str]:
    return [
        binary, "tunnel", "--no-autoupdate",
        "--protocol", protocol or "auto",
        "run", "--token", token,
    ]


def describe_command(args: list[str], secrets: list[str]) -> str:
    """A printable form of a command with every secret redacted."""
    return redact(" ".join(args), secrets)


def spawn_child(name: str, args: list[str], secrets: list[str],
                cwd: Path | None = None) -> subprocess.Popen:
    """Start a child process whose output is redacted before printing."""
    process = subprocess.Popen(
        args,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    def forward() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            print(f"[{name}] {redact(line.rstrip(), secrets)}", flush=True)

    threading.Thread(target=forward, daemon=True).start()
    return process


def stop_child(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=CHILD_STOP_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()


class Bootstrap:
    def __init__(self, environ: dict[str, str] | None = None) -> None:
        self.environ = os.environ if environ is None else environ
        self.secrets: list[str] = []
        self.web: subprocess.Popen | None = None
        self.worker: subprocess.Popen | None = None
        self.tunnel: subprocess.Popen | None = None
        self.stop_requested = False

    def start_web(self) -> None:
        port = resolve_port(self.environ)
        print(f"Starting web app on 0.0.0.0:{port}")
        self.web = spawn_child(
            "web", [sys.executable, "main.py"], self.secrets, cwd=SOURCE_DIR
        )

    def start_worker(self) -> None:
        self.worker = spawn_child(
            "worker", [sys.executable, "worker_main.py"], self.secrets, cwd=SOURCE_DIR
        )

    def start_tunnel(self) -> None:
        token = self.environ.get("CLOUDFLARE_TUNNEL_TOKEN", "").strip()
        if not token:
            print("[bootstrap] CLOUDFLARE_TUNNEL_TOKEN not set; skipping Cloudflare Tunnel.")
            return
        binary = find_or_download_cloudflared(self.secrets)
        if not binary:
            return
        protocol = self.environ.get("CLOUDFLARE_TUNNEL_PROTOCOL", "auto").strip() or "auto"
        args = build_tunnel_command(binary, token, protocol)
        print(f"[bootstrap] starting tunnel: {describe_command(args, self.secrets)}")
        self.tunnel = spawn_child("tunnel", args, self.secrets)

    def stop_all(self) -> None:
        for child in (self.tunnel, self.worker, self.web):
            stop_child(child)

    def run(self) -> int:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "bin").mkdir(parents=True, exist_ok=True)

        fresh = download_source()
        print("[bootstrap] source ready" + (" (fresh download)" if fresh else " (existing copy)"))

        self.secrets = apply_environment(self.environ)
        install_python_dependencies()
        prepare_persistent_frontend(self.environ)
        ensure_frontend(self.environ)

        signal.signal(signal.SIGINT, self._handle_signal)
        signal.signal(signal.SIGTERM, self._handle_signal)

        self.start_web()
        self.start_worker()
        self.start_tunnel()

        worker_restarts = 0
        tunnel_restarts = 0
        while not self.stop_requested:
            time.sleep(MONITOR_INTERVAL_SECONDS)

            if self.web is not None and self.web.poll() is not None:
                code = self.web.returncode
                print(f"[bootstrap] web process exited (code {code}); shutting down.")
                self.stop_all()
                return 1

            if self.worker is not None and self.worker.poll() is not None:
                code = self.worker.returncode
                worker_restarts += 1
                if worker_restarts > WORKER_MAX_RESTARTS:
                    print(f"[bootstrap] worker exited (code {code}) repeatedly; giving up.")
                    self.stop_all()
                    return 1
                print(f"[bootstrap] worker exited (code {code}); restarting "
                      f"({worker_restarts}/{WORKER_MAX_RESTARTS}).")
                time.sleep(RESTART_DELAY_SECONDS)
                self.start_worker()

            if self.tunnel is not None and self.tunnel.poll() is not None:
                code = self.tunnel.returncode
                tunnel_restarts += 1
                if tunnel_restarts > TUNNEL_MAX_RESTARTS:
                    print("[bootstrap] tunnel process terminated repeatedly; "
                          "continuing without the Cloudflare Tunnel.")
                    self.tunnel = None
                else:
                    print(f"[bootstrap] tunnel process exited (code {code}); restarting "
                          f"({tunnel_restarts}/{TUNNEL_MAX_RESTARTS}).")
                    time.sleep(RESTART_DELAY_SECONDS)
                    self.start_tunnel()

        print("[bootstrap] stop requested; shutting down.")
        self.stop_all()
        return 0

    def _handle_signal(self, signum: int, frame: Any) -> None:
        self.stop_requested = True


if __name__ == "__main__":
    raise SystemExit(Bootstrap().run())
