"""Google Drive storage with the OAuth Web flow.

Scope is least-privilege: drive.file, which only sees files this app created.

IMPORTANT — not verifiable in tests: the OAuth consent, token exchange, and
Drive uploads require the user's real Google credentials and are marked as
unverified. Tokens are stored server-side only, optionally encrypted at rest
(WORKSHOP_TOKEN_ENCRYPTION_KEY, a Fernet key). In production, keep refresh
tokens in the platform's secret manager or a database column encrypted with a
managed KMS key; never commit or log them.
"""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

from .config import get_settings

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
FOLDER_MIME = "application/vnd.google-apps.folder"
_OAUTH_IMPORT_ERROR = (
    "Drive dependencies are missing: pip install google-api-python-client "
    "google-auth-httplib2 google-auth-oauthlib"
)


class DriveNotConfigured(RuntimeError):
    pass


def _oauth_libs() -> tuple[Any, ...]:
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import Flow
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload, MediaInMemoryUpload
    except ImportError as exc:
        raise RuntimeError(_OAUTH_IMPORT_ERROR) from exc
    return Request, Credentials, Flow, build, MediaInMemoryUpload, MediaFileUpload


def _token_file() -> Path:
    return Path(get_settings().drive_token_file)


def _write_token_file(data: dict[str, Any]) -> None:
    """Persist credentials server-side, encrypted at rest when a key is set."""
    import json

    settings = get_settings()
    path = _token_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    raw = json.dumps(data).encode("utf-8")
    if settings.drive_token_encryption_key:
        from cryptography.fernet import Fernet

        raw = Fernet(settings.drive_token_encryption_key).encrypt(raw)
    path.write_bytes(raw)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _read_token_file() -> dict[str, Any] | None:
    import json

    settings = get_settings()
    path = _token_file()
    if not path.exists():
        return None
    raw = path.read_bytes()
    if settings.drive_token_encryption_key:
        from cryptography.fernet import Fernet, InvalidToken

        try:
            raw = Fernet(settings.drive_token_encryption_key).decrypt(raw)
        except InvalidToken as exc:
            raise DriveNotConfigured(
                "Drive token file could not be decrypted; re-authorize the app."
            ) from exc
    return json.loads(raw.decode("utf-8"))


def _client_config() -> dict[str, Any]:
    settings = get_settings()
    if not (settings.drive_client_id and settings.drive_client_secret and settings.drive_redirect_uri):
        raise DriveNotConfigured(
            "Google Drive OAuth web client is not configured: set "
            "GOOGLE_DRIVE_CLIENT_ID, GOOGLE_DRIVE_CLIENT_SECRET, and GOOGLE_DRIVE_REDIRECT_URI."
        )
    return {
        "web": {
            "client_id": settings.drive_client_id,
            "client_secret": settings.drive_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [settings.drive_redirect_uri],
        }
    }


def build_authorization_url(state: str) -> str:
    """Authorization URL for the consent screen. Requires real credentials."""
    _, _, Flow, _, _, _ = _oauth_libs()
    flow = Flow.from_client_config(_client_config(), scopes=SCOPES)
    flow.redirect_uri = get_settings().drive_redirect_uri
    authorization_url, _state = flow.authorization_url(
        access_type="offline", include_granted_scopes="false", prompt="consent", state=state,
    )
    return authorization_url


def exchange_code_for_credentials(code: str) -> None:
    """Exchange the OAuth code and store the token server-side."""
    _, _, Flow, _, _, _ = _oauth_libs()
    flow = Flow.from_client_config(_client_config(), scopes=SCOPES)
    flow.redirect_uri = get_settings().drive_redirect_uri
    flow.fetch_token(code=code)
    _write_token_file(json_credentials(flow.credentials))


def json_credentials(credentials: Any) -> dict[str, Any]:
    return {
        "token": credentials.token,
        "refresh_token": credentials.refresh_token,
        "token_uri": credentials.token_uri,
        "client_id": credentials.client_id,
        "client_secret": credentials.client_secret,
        "scopes": credentials.scopes,
    }


class DriveStore:
    """Drive client for saving task results and artifacts under workshop/Task Results."""

    def __init__(self) -> None:
        Request, Credentials, _, build, MediaInMemoryUpload, MediaFileUpload = _oauth_libs()
        self._Request = Request
        self._MediaInMemoryUpload = MediaInMemoryUpload
        self._MediaFileUpload = MediaFileUpload
        data = _read_token_file()
        if data is None:
            raise DriveNotConfigured(
                "No Google Drive token on the server. Start the OAuth web flow at /oauth/drive/start."
            )
        credentials = Credentials.from_authorized_user_info(data, SCOPES)
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
            _write_token_file(json_credentials(credentials))
        if not credentials.valid:
            raise DriveNotConfigured("Google Drive authorization is invalid; re-authorize the app.")
        self.service = build("drive", "v3", credentials=credentials, cache_discovery=False)
        self._results_folder_id: str | None = get_settings().drive_output_folder_id or None

    @staticmethod
    def _escape_query(value: str) -> str:
        return value.replace("\\", "\\\\").replace("'", "\\'")

    def _find_or_create_folder(self, name: str, parent_id: str | None) -> str:
        safe_name = self._escape_query(name)
        parent_clause = f"'{parent_id}' in parents and " if parent_id else "'root' in parents and "
        query = f"{parent_clause}name='{safe_name}' and mimeType='{FOLDER_MIME}' and trashed=false"
        result = self.service.files().list(
            q=query, pageSize=10, fields="files(id,name)", spaces="drive"
        ).execute()
        files = result.get("files", [])
        if files:
            return files[0]["id"]
        metadata: dict[str, Any] = {"name": name, "mimeType": FOLDER_MIME}
        if parent_id:
            metadata["parents"] = [parent_id]
        folder = self.service.files().create(body=metadata, fields="id").execute()
        return folder["id"]

    def results_folder_id(self) -> str:
        if self._results_folder_id:
            return self._results_folder_id
        settings = get_settings()
        root_id = self._find_or_create_folder(settings.drive_root_folder, None)
        self._results_folder_id = self._find_or_create_folder(settings.drive_results_folder, root_id)
        return self._results_folder_id

    def _existing_file(self, name: str) -> dict[str, str] | None:
        folder_id = self.results_folder_id()
        safe_name = self._escape_query(name)
        result = self.service.files().list(
            q=f"'{folder_id}' in parents and name='{safe_name}' and trashed=false",
            pageSize=10,
            fields="files(id,name,webViewLink)",
            spaces="drive",
        ).execute()
        files = result.get("files", [])
        return files[0] if files else None

    def save_result(self, task_id: str, prompt: str, result_text: str) -> dict[str, str]:
        """Create/update one predictable Markdown file so retries don't duplicate it."""
        file_name = f"task-{task_id}-result.md"
        content = f"# Task {task_id}\n\n## Request\n\n{prompt}\n\n## Result\n\n{result_text}\n"
        media = self._MediaInMemoryUpload(content.encode("utf-8"), mimetype="text/markdown", resumable=False)
        existing = self._existing_file(file_name)
        if existing:
            file = self.service.files().update(
                fileId=existing["id"], media_body=media, fields="id,name,webViewLink"
            ).execute()
        else:
            file = self.service.files().create(
                body={"name": file_name, "mimeType": "text/markdown", "parents": [self.results_folder_id()]},
                media_body=media,
                fields="id,name,webViewLink",
            ).execute()
        return {"id": file["id"], "name": file.get("name", file_name), "webViewLink": file.get("webViewLink", "")}

    def upload_artifact(self, task_id: str, local_path: str) -> dict[str, str]:
        """Upload a local output file produced by a task or tool."""
        path = Path(local_path).resolve()
        if not path.is_file():
            raise FileNotFoundError(path)
        safe_base = re.sub(r"[^A-Za-z0-9._-]+", "_", path.name)
        file_name = f"task-{task_id}-{safe_base}"
        existing = self._existing_file(file_name)
        media = self._MediaFileUpload(str(path), resumable=True)
        if existing:
            file = self.service.files().update(
                fileId=existing["id"], media_body=media, fields="id,name,webViewLink"
            ).execute()
        else:
            file = self.service.files().create(
                body={"name": file_name, "parents": [self.results_folder_id()]},
                media_body=media,
                fields="id,name,webViewLink",
            ).execute()
        return {"id": file["id"], "name": file.get("name", file_name), "webViewLink": file.get("webViewLink", "")}


def drive_oauth_configured() -> bool:
    settings = get_settings()
    return bool(settings.drive_client_id and settings.drive_client_secret and settings.drive_redirect_uri)


def drive_token_present() -> bool:
    return _token_file().exists()
