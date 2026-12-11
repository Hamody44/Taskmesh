"""Tests for the Codnex deployment bootstrap.

All credential values used here are fake. These tests never run npm, never
download anything, and never start real processes.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import workshop_codnex_bootstrap_tunnel as bootstrap  # noqa: E402

FAKE_TOKEN = "fake-tunnel-token-for-tests-only"


def test_resolve_port_defaults_to_13279():
    assert bootstrap.resolve_port({}) == 13279
    assert bootstrap.DEFAULT_PORT == 13279


def test_resolve_port_env_overrides():
    assert bootstrap.resolve_port({"PORT": "8000"}) == 8000
    assert bootstrap.resolve_port({"CLOUDFLARE_ORIGIN_PORT": "9000"}) == 9000


def test_resolve_port_prefers_port_over_origin_port():
    assert bootstrap.resolve_port(
        {"PORT": "13279", "CLOUDFLARE_ORIGIN_PORT": "9000"}
    ) == 13279


def test_resolve_port_invalid_value_falls_back_to_default():
    assert bootstrap.resolve_port({"PORT": "not-a-port"}) == 13279


def test_parse_env_file_ignores_comments_and_blank_lines():
    parsed = bootstrap.parse_env_file(
        "# comment\n\nKEY=value\nQUOTED='hello world'\nEMPTY=\n"
    )
    assert parsed == {"KEY": "value", "QUOTED": "hello world", "EMPTY": ""}


def test_collect_secret_values_matches_secret_keys_only():
    env = {
        "CLOUDFLARE_TUNNEL_TOKEN": FAKE_TOKEN,
        "GOOGLE_DRIVE_CLIENT_SECRET": "fake-secret",
        "PORT": "13279",
        "GOOGLE_DRIVE_REDIRECT_URI": "https://example.test/oauth",
    }
    secrets = bootstrap.collect_secret_values(env)
    assert FAKE_TOKEN in secrets
    assert "fake-secret" in secrets
    assert "13279" not in secrets
    assert "https://example.test/oauth" not in secrets


def test_redact_removes_all_secret_values():
    secrets = [FAKE_TOKEN, "fake-drive-secret"]
    text = f"token={FAKE_TOKEN} secret=fake-drive-secret port=13279"
    out = bootstrap.redact(text, secrets)
    assert FAKE_TOKEN not in out
    assert "fake-drive-secret" not in out
    assert "13279" in out


def test_tunnel_command_contains_token_but_description_never_prints_it():
    command = bootstrap.build_tunnel_command("cloudflared", FAKE_TOKEN, "auto")
    assert "--token" in command
    assert FAKE_TOKEN in command
    assert "--no-autoupdate" in command
    description = bootstrap.describe_command(command, [FAKE_TOKEN])
    assert FAKE_TOKEN not in description
    assert "[redacted]" in description


def test_tunnel_command_uses_configured_protocol():
    command = bootstrap.build_tunnel_command("cloudflared", FAKE_TOKEN, "http2")
    assert command[command.index("--protocol") + 1] == "http2"


def test_env_defaults_use_persistent_data_dir(tmp_path):
    defaults = bootstrap.env_defaults(tmp_path)
    assert defaults["PORT"] == "13279"
    assert str(tmp_path / "workshop.db") in defaults["DATABASE_URL"]
    assert defaults["DATABASE_URL"].startswith("sqlite:///")
    assert str(tmp_path / "google-drive-token.json") in defaults["GOOGLE_DRIVE_TOKEN_FILE"]


def test_apply_environment_codnex_vars_take_precedence(tmp_path, monkeypatch):
    data_dir = tmp_path / "workshop-data"
    data_dir.mkdir()
    (data_dir / ".env").write_text(
        f"PORT=7000\nCLOUDFLARE_TUNNEL_TOKEN={FAKE_TOKEN}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(bootstrap, "DATA_DIR", data_dir)
    environ: dict[str, str] = {"PORT": "13279"}
    secrets = bootstrap.apply_environment(environ)
    assert environ["PORT"] == "13279"
    assert environ["CLOUDFLARE_TUNNEL_TOKEN"] == FAKE_TOKEN
    assert FAKE_TOKEN in secrets
    assert "DATABASE_URL" in environ


def test_ensure_frontend_warns_without_npm(tmp_path, capsys):
    environ: dict[str, str] = {"FRONTEND_DIST": str(tmp_path / "missing-dist")}
    bootstrap.ensure_frontend(environ)
    captured = capsys.readouterr()
    assert "frontend/dist" in captured.out
    assert "npm" in captured.out or "Node" in captured.out
    assert "WARNING" in captured.out


def test_ensure_frontend_accepts_prebuilt_dist(tmp_path, capsys):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")
    environ: dict[str, str] = {"FRONTEND_DIST": str(dist)}
    bootstrap.ensure_frontend(environ)
    captured = capsys.readouterr()
    assert "WARNING" not in captured.out
    assert str(dist) in captured.out


def test_prepare_persistent_frontend_sets_env(tmp_path, monkeypatch):
    dist = tmp_path / "frontend-dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(bootstrap, "DATA_DIR", tmp_path)
    environ: dict[str, str] = {}
    assert bootstrap.prepare_persistent_frontend(environ) == str(dist)
    assert environ["FRONTEND_DIST"] == str(dist)


def test_prepare_persistent_frontend_missing_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "DATA_DIR", tmp_path)
    environ: dict[str, str] = {}
    assert bootstrap.prepare_persistent_frontend(environ) is None
    assert "FRONTEND_DIST" not in environ


def test_bootstrap_skip_tunnel_without_token(capsys):
    instance = bootstrap.Bootstrap({"CLOUDFLARE_TUNNEL_TOKEN": ""})
    instance.secrets = []
    instance.start_tunnel()
    assert instance.tunnel is None
    captured = capsys.readouterr()
    assert "skipping" in captured.out


def test_bootstrap_run_skips_tunnel_and_prevents_npm(tmp_path, monkeypatch, capsys):
    data_dir = tmp_path / "workshop-data"
    data_dir.mkdir()
    source = tmp_path / "workshop-source"
    source.mkdir()

    monkeypatch.setattr(bootstrap, "DATA_DIR", data_dir)
    monkeypatch.setattr(bootstrap, "SOURCE_DIR", source)
    monkeypatch.setattr(bootstrap, "download_source", lambda: False)
    monkeypatch.setattr(
        bootstrap, "install_python_dependencies", lambda: None
    )

    calls: list[str] = []

    def fail_npm(*args, **kwargs):  # pragma: no cover
        calls.append("npm")
        raise AssertionError("npm must never run in production bootstrap")

    monkeypatch.setattr("subprocess.Popen", fail_npm)

    instance = bootstrap.Bootstrap({})
    instance.start_tunnel()

    assert instance.tunnel is None
    assert calls == []
    captured = capsys.readouterr()
    assert "CLOUDFLARE_TUNNEL_TOKEN not set" in captured.out


def test_env_file_not_required(tmp_path):
    assert not (tmp_path / ".env").exists()
    defaults = bootstrap.env_defaults(tmp_path)
    assert defaults["PORT"] == "13279"
