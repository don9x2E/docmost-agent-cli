"""Shared Docmost session loading and one-shot re-login support.

The runtime session token stays in .poc/cache/docmost-cli/session.json for
legacy compatibility. A separate Windows-DPAPI-protected credential cache lets
the wrappers refresh that session once when a read-only request returns 401.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import requests

SAFE_RETRY_PATHS = {"/search", "/spaces", "/pages/info", "/pages/sidebar-pages"}


def credential_cache_disabled() -> bool:
    return os.environ.get("DOCMOST_DISABLE_CREDENTIAL_CACHE") == "1"


def session_file(repo_root: Path) -> Path:
    return repo_root / ".poc" / "cache" / "docmost-cli" / "session.json"


def redact(message: str, *secrets: str | None) -> str:
    safe = message or "Unknown error"
    for secret in secrets:
        if secret:
            safe = safe.replace(str(secret), "[REDACTED_TOKEN]")
    return safe


def load_session(repo_root: Path, *, error_cls: type[Exception] = RuntimeError) -> dict[str, Any]:
    if credential_cache_disabled():
        raise error_cls("Docmost credential cache is disabled by DOCMOST_DISABLE_CREDENTIAL_CACHE=1.")

    path = session_file(repo_root)
    if not path.exists():
        raise error_cls(f"Session cache not found: {path}")
    session = json.loads(path.read_text(encoding="utf-8"))
    if not session.get("url") or not session.get("token"):
        raise error_cls(f"Session cache is missing url or token: {path}")
    return session


def _powershell_exe() -> str:
    exe = shutil.which("pwsh") or shutil.which("powershell")
    if not exe:
        raise RuntimeError("PowerShell executable not found")
    return exe


def _refresh_script_path(repo_root: Path) -> Path:
    override = os.environ.get("DOCMOST_SESSION_REFRESH_SCRIPT")
    if override and os.environ.get("DOCMOST_TEST_ALLOW_REFRESH_SCRIPT_OVERRIDE") == "1":
        return Path(override)
    return repo_root / "poc" / "Refresh-DocmostSession.ps1"


def refresh_session(repo_root: Path, *, reason: str, old_token: str | None, error_cls: type[Exception]) -> dict[str, Any]:
    if credential_cache_disabled():
        raise error_cls("Docmost credential cache is disabled by DOCMOST_DISABLE_CREDENTIAL_CACHE=1.")

    script = _refresh_script_path(repo_root)
    if not script.exists():
        raise error_cls(f"Docmost session refresh script not found: {script}")

    try:
        result = subprocess.run(
            [
                _powershell_exe(),
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
                "-RepoRoot",
                str(repo_root),
                "-Reason",
                reason,
                "-Json",
            ],
            cwd=str(repo_root),
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=90,
        )
    except Exception as exc:  # pragma: no cover - defensive subprocess failure path
        raise error_cls(redact(f"Docmost session refresh failed: {exc}", old_token)) from exc

    combined = redact((result.stdout or "") + (result.stderr or ""), old_token).strip()
    if result.returncode != 0:
        detail = f": {combined}" if combined else ""
        raise error_cls(f"Docmost session refresh failed{detail}")

    return load_session(repo_root, error_cls=error_cls)


def is_safe_retry_path(path: str) -> bool:
    return path in SAFE_RETRY_PATHS


class Client:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        repo_root: Path,
        error_cls: type[Exception] = RuntimeError,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.repo_root = repo_root
        self.error_cls = error_cls
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {token}"})
        self.request_count = 0

    def _replace_session(self, fresh: dict[str, Any]) -> None:
        self.base_url = str(fresh["url"]).rstrip("/")
        self.token = str(fresh["token"])
        self.session.headers.update({"Authorization": f"Bearer {self.token}"})

    def post_json(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        timeout: int = 30,
        safe_retry: bool | None = None,
        _retry_on_unauthorized: bool = True,
    ) -> dict[str, Any]:
        self.request_count += 1
        response = self.session.post(f"{self.base_url}/api{path}", json=payload, timeout=timeout)
        if (
            response.status_code == 401
            and _retry_on_unauthorized
            and (is_safe_retry_path(path) if safe_retry is None else safe_retry)
        ):
            fresh = refresh_session(
                self.repo_root,
                reason=f"unauthorized {path}",
                old_token=self.token,
                error_cls=self.error_cls,
            )
            self._replace_session(fresh)
            return self.post_json(
                path,
                payload,
                timeout=timeout,
                safe_retry=False,
                _retry_on_unauthorized=False,
            )

        if not response.ok:
            raise self.error_cls(redact(f"POST {path} failed: HTTP {response.status_code} {response.text[:300]}", self.token))
        try:
            return response.json()
        except ValueError as exc:
            raise self.error_cls(f"POST {path} returned non-JSON response") from exc

    def post_import(self, *, space_id: str, parent_page_id: str | None, title: str, markdown_path: Path) -> dict[str, Any]:
        self.request_count += 1
        with markdown_path.open("rb") as file_handle:
            files = {"file": (f"{title}.md", file_handle, "text/markdown")}
            data: dict[str, str] = {"spaceId": space_id}
            if parent_page_id:
                data["parentPageId"] = parent_page_id
            response = self.session.post(
                f"{self.base_url}/api/pages/import",
                data=data,
                files=files,
                timeout=60,
            )
        if not response.ok:
            raise self.error_cls(redact(f"Import failed: HTTP {response.status_code} {response.text[:300]}", self.token))
        try:
            return response.json()
        except ValueError as exc:
            raise self.error_cls("Import returned non-JSON response") from exc

    def post_file_upload(self, *, page_id: str, file_path: Path) -> dict[str, Any]:
        import mimetypes

        self.request_count += 1
        mime, _ = mimetypes.guess_type(str(file_path))
        content_type = mime or "application/octet-stream"
        with file_path.open("rb") as file_handle:
            files = {"file": (file_path.name, file_handle, content_type)}
            response = self.session.post(
                f"{self.base_url}/api/files/upload",
                data={"pageId": page_id},
                files=files,
                timeout=120,
            )
        if not response.ok:
            raise self.error_cls(
                redact(
                    f"File upload failed ({file_path.name}): HTTP {response.status_code} {response.text[:300]}",
                    self.token,
                )
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise self.error_cls("File upload returned non-JSON response") from exc
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            return payload["data"]
        if isinstance(payload, dict):
            return payload
        raise self.error_cls("File upload returned unexpected JSON shape")
