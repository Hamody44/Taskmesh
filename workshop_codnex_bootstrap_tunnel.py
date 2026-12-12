"""Codnex deployment bootstrap for the workshop application (personal use).

Place this file NEXT TO the application directory on the Codnex server (it is
not part of the replaceable source tree) and run it as the server's startup
command. It:

1. Downloads the workshop/full-replacement branch into ./workshop-source,
   replacing the previous copy atomically. The branch archive is fetched as a
   zip (no git required on the host), size-capped, path-validated against
   zip-slip, and verified to contain the required files before the old source
   is replaced; git clone is used only as a fallback. A failed download never
   destroys the existing source.
2. Preserves and restores server-managed files from ./workshop-data:
   .env, workshop.db, google-drive-token.json, bin/cloudflared,
   frontend-dist. An .env still sitting inside an older workshop-source
   (previous Bootstrap layout) is rescued into workshop-data on first run,
   stored with 0600 permissions, copied back into workshop-source/.env after
   the download, never printed, never replaced by .env.example, and never
   committed. Values exported by Codnex take precedence over .env values.
3. Installs Python dependencies only. Node.js/npm/Vite are never required or
   invoked: the prebuilt frontend/dist (committed to the branch, or kept in
   workshop-data/frontend-dist) is served as-is. If no dist exists, the API
   still deploys and a clear warning is printed.
4. Starts the FastAPI web process (0.0.0.0:<PORT>, default 13279 — matching
   the Cloudflare Service URL http://localhost:13279), the background worker
   (restarted with bounded attempts when it exits), and — only when
   CLOUDFLARE_TUNNEL_TOKEN is configured — the Cloudflare Tunnel
   (cloudflared tunnel --no-autoupdate --protocol <p> run --token <TOKEN>;
   protocol via CLOUDFLARE_TUNNEL_PROTOCOL, default auto; binary downloaded
   per-CPU-architecture to workshop-data/bin/cloudflared, or via the
   CLOUDFLARED_PATH override, when not installed; the tunnel restarts with
   bounded attempts and never takes the web app down).

Secret handling: CLOUDFLARE_TUNNEL_TOKEN and every other credential value is
redacted from all forwarded child-process output and never appears in logs,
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
import platform
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

REPO_URL = "https://github.com/Hamody44/Taskmesh.git"
REPO_ARCHIVE = (
    "https://codeload.github.com/Hamody44/Taskmesh/zip/refs/heads/"
    "workshop/full-replacement"
)
BRANCH = "workshop/full-replacement"

BASE_DIR = Path(__file__).resolve().parent
SOURCE_DIR = BASE_DIR / "workshop-source"
DATA_DIR = BASE_DIR / "workshop-data"
STAGE_DIR = BASE_DIR / ".workshop-source-stage"
BACKUP_DIR = BASE_DIR / ".workshop-source-backup"

DEFAULT_PORT = 13279
MAX_ARCHIVE_BYTES = 50 * 1024 * 1024
CLOUDFLARED_DOWNLOADS = {
    "x86_64": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64",
    "amd64": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64",
    "aarch64": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-arm64",
    "arm64": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-arm64",
}
REQUIRED_SOURCE_FILES = (
    "requirements.txt",
    "main.py",
    "worker_main.py",
    "app/main.py",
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
    """Parse KEY=VALUE lines (an optional `export ` prefix is accepted);
    never prints anything."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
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
        loaded = parse_env_file(env_file.read_text(encoding="utf-8"))
        for key, value in loaded.items():
            environ.setdefault(key, value)
        print(f"[bootstrap] loaded {len(loaded)} values from .env "
              "without overriding platform variables.")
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


def rescue_environment_file() -> None:
    """Move an .env still living inside the replaceable source directory
    (previous Bootstrap layout) into workshop-data before a source refresh,
    with 0600 permissions."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    preserved = DATA_DIR / ".env"
    current = SOURCE_DIR / ".env"
    if current.is_file() and not preserved.is_file():
        shutil.copy2(current, preserved)
        try:
            preserved.chmod(0o600)
        except OSError:
            pass
        print("[bootstrap] preserved the server .env into workshop-data/.")


def restore_environment_file(target_dir: Path) -> None:
    """Restore only the preserved server .env into the staged release;
    .env.example from GitHub must never become the server's .env."""
    preserved = DATA_DIR / ".env"
    if not preserved.is_file():
        return
    target = target_dir / ".env"
    shutil.copy2(preserved, target)
    try:
        target.chmod(0o600)
    except OSError:
        pass


def validate_archive_members(names: list[str]) -> str:
    """Validate zip member paths (no absolute paths, no traversal, one
    top-level directory) and return that top-level directory name."""
    top_level: str | None = None
    for name in names:
        member = PurePosixPath(name)
        if member.is_absolute() or ".." in member.parts:
            raise RuntimeError("Unsafe path found in the downloaded GitHub archive.")
        if not member.parts:
            continue
        if top_level is None:
            top_level = member.parts[0]
        elif member.parts[0] != top_level:
            raise RuntimeError("Unexpected archive layout from GitHub.")
    if not top_level:
        raise RuntimeError("GitHub returned an empty branch archive.")
    return top_level


def verify_source_layout(app_dir: Path) -> None:
    missing = [name for name in REQUIRED_SOURCE_FILES if not (app_dir / name).is_file()]
    if missing:
        raise RuntimeError("The branch is missing required files: " + ", ".join(missing))


def _swap_source(staged_app: Path) -> None:
    """Atomically replace workshop-source with staged_app, rolling back on
    failure. On success returns with no backup/stage leftovers."""
    if SOURCE_DIR.exists():
        os.replace(SOURCE_DIR, BACKUP_DIR)
    try:
        os.replace(staged_app, SOURCE_DIR)
    except Exception:
        if BACKUP_DIR.exists() and not SOURCE_DIR.exists():
            os.replace(BACKUP_DIR, SOURCE_DIR)
        raise
    finally:
        shutil.rmtree(STAGE_DIR, ignore_errors=True)
    shutil.rmtree(BACKUP_DIR, ignore_errors=True)


def _download_archive(staged_app: Path) -> None:
    request = urllib.request.Request(
        REPO_ARCHIVE, headers={"User-Agent": "workshop-codnex-bootstrap/2.0"}
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        declared = response.headers.get("Content-Length")
        if declared and int(declared) > MAX_ARCHIVE_BYTES:
            raise RuntimeError("GitHub branch archive exceeds the 50 MB safety limit.")
        archive_bytes = response.read(MAX_ARCHIVE_BYTES + 1)
    if len(archive_bytes) > MAX_ARCHIVE_BYTES:
        raise RuntimeError("GitHub branch archive exceeds the 50 MB safety limit.")

    with tempfile.NamedTemporaryFile(prefix="workshop-", suffix=".zip", delete=False) as handle:
        archive_path = Path(handle.name)
        handle.write(archive_bytes)
    try:
        with zipfile.ZipFile(archive_path) as archive:
            top_level = validate_archive_members(
                [info.filename for info in archive.infolist()]
            )
            archive.extractall(STAGE_DIR)
    finally:
        archive_path.unlink(missing_ok=True)
    verify_source_layout(staged_app / top_level)


def _clone_branch(staged_dir: Path) -> Path:
    subprocess.run(
        ["git", "clone", "--depth", "1", "--branch", BRANCH, REPO_URL, str(staged_dir)],
        check=True,
    )
    return staged_dir


def download_source() -> bool:
    """Refresh workshop-source from the branch. Tries the zip archive first
    (no git needed), then git clone as a fallback; if both fail an existing
    source copy is reused. Persistent data is never touched.

    Returns True when a fresh copy is in place; False when the existing
    source is being reused."""
    rescue_environment_file()
    shutil.rmtree(STAGE_DIR, ignore_errors=True)
    shutil.rmtree(BACKUP_DIR, ignore_errors=True)
    STAGE_DIR.mkdir(parents=True)

    staged_app: Path | None = None
    errors: list[str] = []
    try:
        try:
            _download_archive(STAGE_DIR)
            staged_app = next(STAGE_DIR.iterdir())
        except Exception as exc:
            errors.append(f"archive: {type(exc).__name__}: {exc}")
            shutil.rmtree(STAGE_DIR, ignore_errors=True)
            STAGE_DIR.mkdir(parents=True)
            try:
                _clone_branch(STAGE_DIR / "src")
                staged_app = STAGE_DIR / "src"
                verify_source_layout(staged_app)
            except Exception as exc2:
                errors.append(f"git: {type(exc2).__name__}: {exc2}")
    finally:
        if staged_app is None:
            shutil.rmtree(STAGE_DIR, ignore_errors=True)

    if staged_app is None:
        if SOURCE_DIR.is_dir():
            print("[bootstrap] WARNING: source download failed (" +
                  "; ".join(errors) + "); reusing the existing workshop-source copy.")
            return False
        raise SystemExit(
            "[bootstrap] source download failed and no existing workshop-source exists."
        )

    restore_environment_file(staged_app)
    _swap_source(staged_app)
    print("[bootstrap] downloaded workshop/full-replacement into ./workshop-source")
    return True


def install_python_dependencies() -> None:
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
         "-r", "requirements.txt"],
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


def find_or_download_cloudflared(secrets: list[str], environ: dict[str, str]) -> str | None:
    configured = environ.get("CLOUDFLARED_PATH", "").strip()
    if configured:
        path = shutil.which(configured) or configured
        if not Path(path).is_file():
            print(f"[bootstrap] WARNING: CLOUDFLARED_PATH does not exist: {configured}; "
                  "continuing without the Cloudflare Tunnel.")
            return None
        return path
    existing = shutil.which("cloudflared")
    if existing:
        return existing
    target = DATA_DIR / "bin" / "cloudflared"
    if target.is_file() and os.access(target, os.X_OK):
        return str(target)
    machine = platform.machine().lower()
    url = CLOUDFLARED_DOWNLOADS.get(machine)
    if not url:
        print(redact(
            f"[bootstrap] WARNING: unsupported CPU architecture for cloudflared: "
            f"{machine}; continuing without the Cloudflare Tunnel.",
            secrets,
        ))
        return None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        print("[bootstrap] downloading cloudflared ...")
        tmp = target.with_suffix(".download")
        request = urllib.request.Request(
            url, headers={"User-Agent": "workshop-codnex-bootstrap/2.0"}
        )
        with urllib.request.urlopen(request, timeout=120) as response, tmp.open("wb") as out:
            shutil.copyfileobj(response, out)
        mode = tmp.stat().st_mode
        tmp.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        os.replace(tmp, target)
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
        binary = find_or_download_cloudflared(self.secrets, self.environ)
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
