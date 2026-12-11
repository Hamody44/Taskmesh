#!/usr/bin/env python3
"""Google Drive storage adapter for the single-user local prototype.

Uses the least-privilege drive.file scope. Run `python google_drive_storage.py authorize`
once on the machine that will run the worker.
"""
from __future__ import annotations

import argparse
import os
import re
import stat
from pathlib import Path
from typing import Any

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
CLIENT_FILE = Path(os.getenv("GOOGLE_DRIVE_CLIENT_FILE", "secrets/drive-oauth-client.json"))
TOKEN_FILE = Path(os.getenv("GOOGLE_DRIVE_TOKEN_FILE", "secrets/google-drive-token.json"))
ROOT_FOLDER_NAME = os.getenv("GOOGLE_DRIVE_ROOT_FOLDER", "workshop")
RESULTS_FOLDER_NAME = os.getenv("GOOGLE_DRIVE_RESULTS_FOLDER", "Task Results")
FOLDER_MIME = "application/vnd.google-apps.folder"


def _dependencies() -> tuple[Any, Any, Any, Any]:
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaInMemoryUpload, MediaFileUpload
    except ImportError as exc:
        raise RuntimeError(
            "Install Drive dependencies: pip install google-api-python-client "
            "google-auth-httplib2 google-auth-oauthlib"
        ) from exc
    return Request, Credentials, InstalledAppFlow, (build, MediaInMemoryUpload, MediaFileUpload)


def authorize() -> None:
    Request, Credentials, InstalledAppFlow, _ = _dependencies()
    if not CLIENT_FILE.exists():
        raise RuntimeError(f"OAuth client JSON not found: {CLIENT_FILE}")
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        TOKEN_FILE.parent.chmod(0o700)
    except OSError:
        pass
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), SCOPES)
    credentials = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")
    try:
        TOKEN_FILE.chmod(0o600)
    except OSError:
        pass
    print(f"Drive authorization saved to {TOKEN_FILE}")


class DriveStore:
    def __init__(self) -> None:
        Request, Credentials, _, libs = _dependencies()
        build, self._MediaInMemoryUpload, self._MediaFileUpload = libs
        if not TOKEN_FILE.exists():
            raise RuntimeError(f"No Drive token. First run: python google_drive_storage.py authorize")
        credentials = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
            TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")
            try:
                TOKEN_FILE.chmod(0o600)
            except OSError:
                pass
        if not credentials.valid:
            raise RuntimeError("Google Drive authorization is invalid. Run the authorize command again.")
        self.service = build("drive", "v3", credentials=credentials, cache_discovery=False)
        self._results_folder_id: str | None = os.getenv("GOOGLE_DRIVE_OUTPUT_FOLDER_ID")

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
        metadata = {"name": name, "mimeType": FOLDER_MIME}
        if parent_id:
            metadata["parents"] = [parent_id]
        folder = self.service.files().create(body=metadata, fields="id").execute()
        return folder["id"]

    def results_folder_id(self) -> str:
        if self._results_folder_id:
            return self._results_folder_id
        root_id = self._find_or_create_folder(ROOT_FOLDER_NAME, None)
        self._results_folder_id = self._find_or_create_folder(RESULTS_FOLDER_NAME, root_id)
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
        """Create/update one predictable Markdown file, so retrying an upload won't duplicate it."""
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
        """Upload a local output file; callers should only pass files they intend to share with Drive."""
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Authorize Google Drive for the workshop prototype")
    parser.add_argument("command", choices=["authorize"])
    args = parser.parse_args()
    if args.command == "authorize":
        authorize()


if __name__ == "__main__":
    main()
