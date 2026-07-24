import json
import unittest
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FIRST_LOGIN_CMD = REPO / "Docmost-First-Login.cmd"
SEARCH_SCRIPT = REPO / "poc" / "search-docmost-token.ps1"
PROTECT_SCRIPT = REPO / "poc" / "Protect-DocmostPocSecrets.ps1"
UPLOAD_SCRIPT = REPO / "poc" / "Upload-DocmostMarkdown.ps1"
LINK_SCRIPT = REPO / "poc" / "Add-DocmostPageLinks.ps1"
AGENT_SCRIPT = REPO / "poc" / "Docmost-Agent.ps1"
PACKAGE_SCRIPT = REPO / "poc" / "New-DocmostAgentPackage.ps1"
CREDENTIAL_CACHE_SCRIPT = REPO / "poc" / "Docmost-CredentialCache.ps1"
NODE_WRAPPER = REPO / "bin" / "docmost-agent.js"

TOKEN = "test-token-for-tests"
EXPIRED_TOKEN = "expired-token-for-tests"
FRESH_TOKEN = "fresh-token-for-tests"
PASSWORD_SECRET = "password-secret-for-tests"


def run_pwsh(args, cwd=REPO, timeout=30, env=None):
    exe = shutil.which("pwsh") or shutil.which("powershell")
    assert exe, "PowerShell executable not found"
    child_env = os.environ.copy()
    if env:
        child_env.update(env)
    result = subprocess.run(
        [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", *args],
        cwd=str(cwd),
        env=child_env,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    return result


def ps_quote(value: Path | str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


class SearchHandler(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, fmt, *args):
        return

    def _send(self, payload, status=200):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        SearchHandler.requests.append({"path": self.path, "body": body, "auth": self.headers.get("Authorization", "")})
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._send({"message": "unauthorized"}, 401)
        if self.path != "/api/search":
            return self._send({"message": "not found"}, 404)

        query = body.get("query")
        cursor = body.get("cursor")
        if query == "RUNBOOK" and not cursor:
            return self._send({
                "data": {
                    "items": [
                        {"id": "p1", "slugId": "s1", "title": "RUNBOOK 첫 문서", "highlight": "body", "space": {"name": "S", "slug": "s"}, "updatedAt": "2026-01-01T00:00:00Z", "rank": 0.9},
                        {"id": "body-only", "slugId": "sb", "title": "본문만 매칭", "highlight": "RUNBOOK in body", "space": {"name": "S", "slug": "s"}, "updatedAt": "2026-01-01T00:00:00Z", "rank": 0.5},
                    ],
                    "cursor": "next-abp",
                }
            })
        if query == "RUNBOOK" and cursor == "next-abp":
            return self._send({
                "data": {
                    "items": [
                        {"id": "p2", "slugId": "s2", "title": "두 번째 RUNBOOK 문서", "highlight": "body", "space": {"name": "S", "slug": "s"}, "updatedAt": "2026-01-02T00:00:00Z", "rank": 0.8},
                    ],
                    "cursor": None,
                }
            })
        if query == "Handbook":
            return self._send({
                "data": {
                    "items": [
                        {"id": "p3", "slugId": "s3", "title": "Handbook(RUNBOOK) 에러 처리", "highlight": "body", "space": {"name": "S", "slug": "s"}, "updatedAt": "2026-01-03T00:00:00Z", "rank": 1.0},
                        {"id": "p1", "slugId": "s1", "title": "RUNBOOK 첫 문서", "highlight": "duplicate", "space": {"name": "S", "slug": "s"}, "updatedAt": "2026-01-01T00:00:00Z", "rank": 0.7},
                    ],
                    "cursor": None,
                }
            })
        return self._send({"data": {"items": [], "cursor": None}})


def serve_mock():
    SearchHandler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), SearchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


class ReloginSearchHandler(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, fmt, *args):
        return

    def _send(self, payload, status=200):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        auth = self.headers.get("Authorization", "")
        ReloginSearchHandler.requests.append({"path": self.path, "body": body, "auth": auth})
        if auth == f"Bearer {EXPIRED_TOKEN}":
            return self._send({"message": "expired"}, 401)
        if auth != f"Bearer {FRESH_TOKEN}":
            return self._send({"message": "unauthorized"}, 401)
        if self.path != "/api/search":
            return self._send({"message": "not found"}, 404)
        return self._send({
            "data": {
                "items": [{"id": "fresh-1", "slugId": "fresh", "title": "Fresh token result", "space": {"name": "S"}, "rank": 1.0}],
                "cursor": None,
            }
        })


def serve_relogin_search_mock():
    ReloginSearchHandler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), ReloginSearchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def write_session(repo_root: Path, url: str, token: str = TOKEN):
    session_file = repo_root / ".poc" / "cache" / "docmost-cli" / "session.json"
    session_file.parent.mkdir(parents=True, exist_ok=True)
    session_file.write_text(json.dumps({"token": token, "url": url, "email": "test@example.com", "created_at": "2026-05-20T00:00:00Z"}), encoding="utf-8")


def write_fake_refresh_script(repo_root: Path, token: str = FRESH_TOKEN) -> Path:
    script = repo_root / "fake-refresh-session.ps1"
    script.write_text(
        f"""
param([string]$RepoRoot, [string]$Reason, [switch]$Json)
$sessionFile = Join-Path $RepoRoot '.poc\\cache\\docmost-cli\\session.json'
$session = Get-Content -Raw -LiteralPath $sessionFile | ConvertFrom-Json
$session.token = {ps_quote(token)}
$sessionText = $session | ConvertTo-Json -Depth 8
[System.IO.File]::WriteAllText($sessionFile, $sessionText, [System.Text.UTF8Encoding]::new($false))
$marker = Join-Path $RepoRoot '.poc\\cache\\docmost-cli\\refresh-called.txt'
Add-Content -LiteralPath $marker -Value 'called' -Encoding UTF8
if ($Json) {{ [pscustomobject]@{{ status = 'refreshed'; reason = $Reason }} | ConvertTo-Json -Depth 3 }}
""".strip(),
        encoding="utf-8",
    )
    return script


def count_fake_refresh_calls(repo_root: Path) -> int:
    marker = repo_root / ".poc" / "cache" / "docmost-cli" / "refresh-called.txt"
    if not marker.exists():
        return 0
    return len([line for line in marker.read_text(encoding="utf-8-sig").splitlines() if line.strip()])


class UploadHandler(BaseHTTPRequestHandler):
    requests = []
    created_id = "upload-1"
    space_id = "space-msw"
    parent_id = "parent-06"
    duplicate_before_upload = False
    rich_existing_before_upload = False
    upload_count = 0
    last_update_body = None

    def log_message(self, fmt, *args):
        return

    def _send(self, payload, status=200, content_type="application/json; charset=utf-8"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        return self.rfile.read(length) if length else b""

    def _read_json(self):
        raw = self._read_body()
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8") or "{}")

    def do_POST(self):
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._send({"message": "unauthorized"}, 401)

        if self.path == "/api/pages/import":
            raw = self._read_body()
            UploadHandler.requests.append({"path": self.path, "content_type": self.headers.get("Content-Type", ""), "body_len": len(raw)})
            if b"Sample Runbook" not in raw:
                return self._send({"message": "markdown missing"}, 400)
            return self._send({"data": {"id": self.created_id}})

        if self.path == "/api/files/upload":
            raw = self._read_body()
            UploadHandler.upload_count += 1
            filename = "shot.png"
            disposition = self.headers.get("Content-Type", "")
            # multipart body usually contains filename="..."
            marker = b'filename="'
            if marker in raw:
                start = raw.find(marker) + len(marker)
                end = raw.find(b'"', start)
                if end > start:
                    filename = raw[start:end].decode("utf-8", errors="ignore") or filename
            file_id = f"file-{UploadHandler.upload_count}"
            UploadHandler.requests.append(
                {
                    "path": self.path,
                    "content_type": disposition,
                    "body_len": len(raw),
                    "fileName": filename,
                    "id": file_id,
                }
            )
            return self._send(
                {
                    "id": file_id,
                    "fileName": filename.replace(" ", "_"),
                    "fileSize": len(raw),
                    "fileExt": Path(filename).suffix or ".png",
                    "mimeType": "image/png",
                    "type": "file",
                    "pageId": self.created_id,
                }
            )

        body = self._read_json()
        UploadHandler.requests.append({"path": self.path, "body": body})

        if self.path == "/api/spaces":
            return self._send({"data": {"items": [{"id": self.space_id, "name": "실장기SW", "slug": "docs"}]}})

        if self.path == "/api/pages/sidebar-pages":
            if body.get("pageId") == self.parent_id:
                items = []
                imported = any(r["path"] == "/api/pages/import" for r in self.requests)
                moved = any(r["path"] == "/api/pages/move" for r in self.requests)
                replaced_after_import = imported and any(
                    r["path"] == "/api/pages/update"
                    and isinstance(r.get("body"), dict)
                    and r["body"].get("operation") == "replace"
                    for r in self.requests
                )
                if moved or replaced_after_import:
                    items = [{"id": self.created_id, "title": "Sample-Runbook", "slugId": "slug-upload", "parentPageId": self.parent_id, "hasChildren": False}]
                elif self.duplicate_before_upload:
                    items = [{"id": "existing-1", "title": "Sample-Runbook", "slugId": "existing", "parentPageId": self.parent_id, "hasChildren": False}]
                return self._send({"data": {"items": items, "cursor": None}})
            return self._send({"data": {"items": [{"id": self.parent_id, "title": "Guides", "slugId": "parent-slug", "parentPageId": None, "hasChildren": True}], "cursor": None}})

        if self.path == "/api/pages/info":
            if body.get("pageId") == self.parent_id:
                return self._send({"data": {"id": self.parent_id, "title": "Guides", "spaceId": self.space_id, "parentPageId": None}})
            if body.get("pageId") == "existing-1":
                content = {"type": "doc", "content": [{"type": "text", "text": "Sample Runbook는 Docmost automation Windows DPAPI"}]}
                if self.rich_existing_before_upload:
                    content = {"type": "doc", "content": [pm_link_item("기존링크", "http://example.local/existing")]}
                return self._send({"data": {"id": "existing-1", "slugId": "existing", "title": "Sample-Runbook", "spaceId": self.space_id, "parentPageId": self.parent_id, "content": content}})
            if body.get("pageId") == self.created_id:
                text = "Sample Runbook는 Docmost automation Windows DPAPI"
                if isinstance(UploadHandler.last_update_body, dict) and UploadHandler.last_update_body.get("content"):
                    text = str(UploadHandler.last_update_body.get("content"))
                return self._send({"data": {"id": self.created_id, "slugId": "slug-upload", "title": "Sample-Runbook", "spaceId": self.space_id, "parentPageId": self.parent_id, "content": {"type": "doc", "content": [{"type": "text", "text": text}]}}})
            return self._send({"message": "not found"}, 404)

        if self.path == "/api/pages/update":
            UploadHandler.last_update_body = body
            return self._send({"success": True})
        if self.path == "/api/pages/move":
            return self._send({"success": True})
        if self.path == "/api/pages/export":
            return self._send({"message": "export should not be called"}, 500)
        return self._send({"message": "not found", "path": self.path}, 404)


class UploadReloginThenImport401Handler(BaseHTTPRequestHandler):
    requests = []
    space_id = "space-msw"
    parent_id = "parent-06"

    def log_message(self, fmt, *args):
        return

    def _send(self, payload, status=200, content_type="application/json; charset=utf-8"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        return self.rfile.read(length) if length else b""

    def _read_json(self):
        raw = self._read_body()
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8") or "{}")

    def do_POST(self):
        auth = self.headers.get("Authorization", "")
        if self.path == "/api/pages/import":
            raw = self._read_body()
            UploadReloginThenImport401Handler.requests.append({"path": self.path, "auth": auth, "body_len": len(raw)})
        else:
            body = self._read_json()
            UploadReloginThenImport401Handler.requests.append({"path": self.path, "auth": auth, "body": body})

        if auth == f"Bearer {EXPIRED_TOKEN}":
            return self._send({"message": "expired"}, 401)
        if auth != f"Bearer {FRESH_TOKEN}":
            return self._send({"message": "unauthorized"}, 401)

        if self.path == "/api/spaces":
            return self._send({"data": {"items": [{"id": self.space_id, "name": "실장기SW", "slug": "docs"}]}})
        if self.path == "/api/pages/sidebar-pages":
            body = UploadReloginThenImport401Handler.requests[-1].get("body") or {}
            if body.get("pageId") == self.parent_id:
                return self._send({"data": {"items": [], "cursor": None}})
            return self._send({"data": {"items": [{"id": self.parent_id, "title": "Guides", "slugId": "parent-slug", "parentPageId": None, "hasChildren": False}], "cursor": None}})
        if self.path == "/api/pages/import":
            return self._send({"message": "write token rejected"}, 401)
        return self._send({"message": "not found", "path": self.path}, 404)


def serve_upload_mock():
    UploadHandler.requests = []
    UploadHandler.duplicate_before_upload = False
    UploadHandler.rich_existing_before_upload = False
    UploadHandler.upload_count = 0
    UploadHandler.last_update_body = None
    server = ThreadingHTTPServer(("127.0.0.1", 0), UploadHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def serve_upload_relogin_then_import_401_mock():
    UploadReloginThenImport401Handler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), UploadReloginThenImport401Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def pm_link_item(title, href):
    return {
        "type": "listItem",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {
                        "type": "text",
                        "text": title,
                        "marks": [{"type": "link", "attrs": {"href": href, "target": "_blank"}}],
                    }
                ],
            }
        ],
    }


def initial_link_doc():
    return {
        "type": "doc",
        "content": [
            {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Related documents"}]},
            {"type": "orderedList", "attrs": {"start": 1}, "content": [pm_link_item("Existing AI note", "http://example.local/old-ai")]},
            {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Tooling"}]},
            {"type": "orderedList", "attrs": {"start": 1}, "content": [pm_link_item("Existing tool", "http://example.local/old-tool")]},
        ],
    }


def collect_test_links(node):
    if isinstance(node, list):
        result = []
        for child in node:
            result.extend(collect_test_links(child))
        return result
    if not isinstance(node, dict):
        return []
    result = []
    if node.get("type") == "text":
        for mark in node.get("marks") or []:
            if mark.get("type") == "link":
                result.append((node.get("text"), (mark.get("attrs") or {}).get("href")))
    for child in node.get("content") or []:
        result.extend(collect_test_links(child))
    return result


class LinkJsonHandler(BaseHTTPRequestHandler):
    requests = []
    page_doc = None
    page_id = "page-ai-sw"

    def log_message(self, fmt, *args):
        return

    def _send(self, payload, status=200):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        LinkJsonHandler.requests.append({"path": self.path, "body": body, "auth": self.headers.get("Authorization", "")})
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._send({"message": "unauthorized"}, 401)
        if body.get("pageId") != self.page_id:
            return self._send({"message": "not found"}, 404)
        if self.path == "/api/pages/info":
            return self._send({"data": {"id": self.page_id, "title": "AI를 활용한 SW", "content": self.page_doc}})
        if self.path == "/api/pages/update":
            if body.get("format") != "json" or body.get("operation") != "replace":
                return self._send({"message": "expected JSON replace"}, 400)
            if not isinstance(body.get("content"), dict):
                return self._send({"message": "content must remain JSON object"}, 400)
            LinkJsonHandler.page_doc = body["content"]
            return self._send({"success": True})
        return self._send({"message": "not found"}, 404)


def serve_link_mock():
    LinkJsonHandler.requests = []
    LinkJsonHandler.page_doc = initial_link_doc()
    server = ThreadingHTTPServer(("127.0.0.1", 0), LinkJsonHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


class DocmostPocTests(unittest.TestCase):
    def test_open_source_package_metadata_and_node_wrapper(self):
        package_json = REPO / "package.json"
        assert package_json.exists(), "npm package metadata must exist at the repository root"
        pkg = json.loads(package_json.read_text(encoding="utf-8"))
        assert pkg["name"] == "docmost-agent-cli"
        assert pkg.get("private") is not True
        assert pkg["license"] == "MIT"
        assert "agent" in pkg["description"].lower()
        assert pkg["bin"] == {"docmost-agent": "bin/docmost-agent.js"}
        assert "poc/examples/ai-sw-links.json" not in pkg.get("files", [])
        assert "poc/examples/plane-glider-links.json" not in pkg.get("files", [])
        assert NODE_WRAPPER.exists(), "npm bin wrapper must exist"
        wrapper = NODE_WRAPPER.read_text(encoding="utf-8")
        assert "Docmost-Agent.ps1" in wrapper
        assert "child_process" in wrapper

    def test_open_source_public_surfaces_do_not_embed_private_docmost_defaults(self):
        public_files = [
            REPO / "README.md",
            REPO / "poc" / "README.md",
            REPO / "poc" / "AGENT_QUICKSTART.md",
            REPO / "poc" / "setup-live-docmost-session.ps1",
        ]
        for path in public_files:
            assert path.exists(), f"public OSS surface is missing: {path.relative_to(REPO)}"
        combined = "\n".join(path.read_text(encoding="utf-8") for path in public_files)
        assert "private.example.invalid" not in combined
        assert "X:\\private-path" not in combined
        assert "Y:\\private-path" not in combined
        assert "private intranet" not in combined
        assert "Sample-Runbook" not in combined
        assert "DOCMOST_URL" in combined
        assert "https://docmost.example.com" in combined

    def test_local_only_guards_exist(self):
        gitignore = REPO / ".gitignore"
        assert gitignore.exists(), ".gitignore must exist"
        assert ".poc/" in gitignore.read_text(encoding="utf-8"), ".poc/ must be ignored"
        readme = REPO / ".poc" / "README.local-only.md"
        assert readme.exists(), ".poc local-only README must exist"
        text = readme.read_text(encoding="utf-8")
        assert "session.json" in text and "토큰" in text
        assert PROTECT_SCRIPT.exists(), "ACL protection script must exist"
        assert UPLOAD_SCRIPT.exists(), "upload wrapper must exist"
        assert FIRST_LOGIN_CMD.exists(), "first-login CMD launcher must exist"
        first_login = FIRST_LOGIN_CMD.read_text(encoding="utf-8")
        assert "Docmost-Agent.ps1" in first_login
        assert "SetupSession" in first_login
        assert "DOCMOST_PASSWORD" in first_login
        assert CREDENTIAL_CACHE_SCRIPT.exists(), "DPAPI credential cache helper must exist"

    def test_credential_cache_protects_password_without_plaintext(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            command = "\n".join([
                f". {ps_quote(CREDENTIAL_CACHE_SCRIPT)}",
                (
                    "$meta = Write-DocmostCredentialCache "
                    f"-RepoRoot {ps_quote(tmp_root)} "
                    "-Url 'http://docmost.local' "
                    "-Email 'user@example.com' "
                    f"-Password {ps_quote(PASSWORD_SECRET)} "
                    f"-Token {ps_quote(TOKEN)} "
                    "-RefreshToken 'refresh-secret'"
                ),
                f"$read = Read-DocmostCredentialCache -RepoRoot {ps_quote(tmp_root)}",
                "[pscustomobject]@{ hasPassword = [bool]$meta.hasPassword; passwordMatches = ($read.password -eq 'password-secret-for-tests'); tokenMatches = ($read.token -eq 'test-token-for-tests'); emailMatches = ($read.email -eq 'user@example.com') } | ConvertTo-Json -Depth 5",
            ])
            result = run_pwsh(["-Command", command])
            combined = result.stdout + result.stderr
            assert PASSWORD_SECRET not in combined, "password must never be printed"
            assert TOKEN not in combined, "token must never be printed"
            assert result.returncode == 0, combined
            payload = json.loads(result.stdout)
            assert payload["hasPassword"] is True
            assert payload["passwordMatches"] is True
            assert payload["tokenMatches"] is True
            assert payload["emailMatches"] is True

            cache_file = tmp_root / ".poc" / "cache" / "docmost-cli" / "credentials.dpapi.json"
            raw = cache_file.read_text(encoding="utf-8")
            assert PASSWORD_SECRET not in raw
            assert TOKEN not in raw
            assert "refresh-secret" not in raw


    def test_search_wrapper_title_only_all_pages_dedup_json_and_outfile(self):
        server = serve_mock()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}")
                out_file = tmp_root / "out" / "results.json"
                result = run_pwsh([
                    "-File", str(SEARCH_SCRIPT),
                    "-Queries", "RUNBOOK", "Handbook",
                    "-TitleOnly",
                    "-AllPages",
                    "-TitleRegex", "RUNBOOK|Handbook",
                    "-OutFile", str(out_file),
                    "-Json",
                    "-RepoRoot", str(tmp_root),
                ])
                assert result.returncode == 0, result.stderr + result.stdout
                items = json.loads(result.stdout)
                ids = [item["id"] for item in items]
                assert ids == ["p3", "p1", "p2"] or set(ids) == {"p1", "p2", "p3"}
                assert "body-only" not in ids, "TitleOnly must exclude body-only matches"
                assert out_file.exists(), "-OutFile must write result JSON"
                assert json.loads(out_file.read_text(encoding="utf-8"))
                cursors = [r["body"].get("cursor") for r in SearchHandler.requests if r["body"].get("query") == "RUNBOOK"]
                assert "next-abp" in cursors, "AllPages must follow cursor"
        finally:
            server.shutdown()
            server.server_close()


    def test_search_wrapper_relogins_once_after_unauthorized_read(self):
        server = serve_relogin_search_mock()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}", token=EXPIRED_TOKEN)
                fake_refresh = write_fake_refresh_script(tmp_root)
                result = run_pwsh([
                    "-File", str(SEARCH_SCRIPT),
                    "-Queries", "RUNBOOK",
                    "-RepoRoot", str(tmp_root),
                    "-Json",
                ], env={"DOCMOST_SESSION_REFRESH_SCRIPT": str(fake_refresh), "DOCMOST_TEST_ALLOW_REFRESH_SCRIPT_OVERRIDE": "1"})
                combined = result.stdout + result.stderr
                assert EXPIRED_TOKEN not in combined
                assert FRESH_TOKEN not in combined
                assert result.returncode == 0, combined
                items = json.loads(result.stdout)
                assert [item["id"] for item in items] == ["fresh-1"]
                assert count_fake_refresh_calls(tmp_root) == 1
                assert [r["auth"] for r in ReloginSearchHandler.requests] == [
                    f"Bearer {EXPIRED_TOKEN}",
                    f"Bearer {FRESH_TOKEN}",
                ]
        finally:
            server.shutdown()
            server.server_close()


    def test_search_wrapper_benchmark_metadata_and_no_token_leak(self):
        server = serve_mock()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}")
                result = run_pwsh([
                    "-File", str(SEARCH_SCRIPT),
                    "-Queries", "RUNBOOK",
                    "-Benchmark",
                    "-RepoRoot", str(tmp_root),
                    "-Json",
                ])
                combined = result.stdout + result.stderr
                assert TOKEN not in combined, "token must never be printed"
                assert result.returncode == 0, combined
                payload = json.loads(result.stdout)
                assert "items" in payload and "benchmark" in payload
                assert payload["benchmark"]["requestCount"] >= 1
                assert payload["benchmark"]["elapsedMs"] >= 0
        finally:
            server.shutdown()
            server.server_close()

    def test_agent_wrapper_delegates_search_json_no_token_leak(self):
        server = serve_mock()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}")
                result = run_pwsh([
                    "-File", str(AGENT_SCRIPT),
                    "-Action", "Search",
                    "-Queries", "RUNBOOK", "Handbook",
                    "-TitleOnly",
                    "-AllPages",
                    "-TitleRegex", "RUNBOOK|Handbook",
                    "-RepoRoot", str(tmp_root),
                    "-Json",
                ])
                combined = result.stdout + result.stderr
                assert TOKEN not in combined, "agent search must not print the token"
                assert result.returncode == 0, combined
                items = json.loads(result.stdout)
                assert {item["id"] for item in items} == {"p1", "p2", "p3"}
        finally:
            server.shutdown()
            server.server_close()

    def test_protect_script_restricts_session_acl(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            write_session(tmp_root, "http://127.0.0.1:1")
            result = run_pwsh(["-File", str(PROTECT_SCRIPT), "-RepoRoot", str(tmp_root)])
            assert result.returncode == 0, result.stderr + result.stdout
            session_file = tmp_root / ".poc" / "cache" / "docmost-cli" / "session.json"
            session_literal = str(session_file).replace("'", "''")
            acl_result = run_pwsh([
                "-Command",
                f"$acl=(Get-Acl -LiteralPath '{session_literal}').Access | Select-Object @{{n='Identity';e={{$_.IdentityReference.Value}}}},IsInherited; $acl | ConvertTo-Json -Depth 3",
            ])
            assert acl_result.returncode == 0, acl_result.stderr + acl_result.stdout
            acl = json.loads(acl_result.stdout)
            if isinstance(acl, dict):
                acl = [acl]
            identities = {entry["Identity"] for entry in acl}
            assert "BUILTIN\\Users" not in identities
            assert "NT AUTHORITY\\Authenticated Users" not in identities
            assert all(entry["IsInherited"] is False for entry in acl)

    def test_upload_markdown_wrapper_resolves_parent_imports_and_verifies_without_export(self):
        server = serve_upload_mock()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}")
                md = tmp_root / "INTRODUCTION.md"
                md.write_text("# Sample Runbook\n\nSample Runbook는 Docmost automation 테스트입니다.\n\nWindows DPAPI\n", encoding="utf-8")
                out_file = tmp_root / "receipt.json"
                result = run_pwsh([
                    "-File", str(UPLOAD_SCRIPT),
                    "-MarkdownPath", str(md),
                    "-Title", "Sample-Runbook",
                    "-SpaceSlug", "docs",
                    "-ParentTitle", "Guides",
                    "-VerifyText", "Sample Runbook는 Docmost automation", "DPAPI",
                    "-OutFile", str(out_file),
                    "-RepoRoot", str(tmp_root),
                    "-Json",
                ], timeout=60)
                combined = result.stdout + result.stderr
                assert TOKEN not in combined, "token must never be printed"
                assert result.returncode == 0, combined
                receipt = json.loads(result.stdout)
                assert receipt["status"] == "uploaded"
                assert receipt["pageId"] == UploadHandler.created_id
                assert receipt["title"] == "Sample-Runbook"
                assert receipt["space"]["slug"] == "docs"
                assert receipt["parent"]["title"] == "Guides"
                assert receipt["foundInParentChildren"] is True
                assert all(v is True for v in receipt["contentVerification"].values())
                assert out_file.exists()
                paths = [r["path"] for r in UploadHandler.requests]
                assert "/api/pages/import" in paths
                assert "/api/pages/update" in paths
                assert "/api/pages/move" in paths
                assert "/api/pages/export" not in paths, "verification must avoid slow/unsupported export endpoint"
        finally:
            server.shutdown()
            server.server_close()

    def test_upload_relogin_for_safe_read_but_does_not_retry_import_write(self):
        server = serve_upload_relogin_then_import_401_mock()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}", token=EXPIRED_TOKEN)
                fake_refresh = write_fake_refresh_script(tmp_root)
                md = tmp_root / "INTRODUCTION.md"
                md.write_text("# Sample Runbook\n\nSample Runbook는 Docmost automation 테스트입니다.\n", encoding="utf-8")
                result = run_pwsh([
                    "-File", str(UPLOAD_SCRIPT),
                    "-MarkdownPath", str(md),
                    "-Title", "Sample-Runbook",
                    "-SpaceSlug", "docs",
                    "-ParentTitle", "Guides",
                    "-RepoRoot", str(tmp_root),
                    "-Json",
                ], env={"DOCMOST_SESSION_REFRESH_SCRIPT": str(fake_refresh), "DOCMOST_TEST_ALLOW_REFRESH_SCRIPT_OVERRIDE": "1"}, timeout=60)
                combined = result.stdout + result.stderr
                assert EXPIRED_TOKEN not in combined
                assert FRESH_TOKEN not in combined
                assert result.returncode != 0, "import 401 must fail instead of retrying a non-idempotent write"
                assert count_fake_refresh_calls(tmp_root) == 1
                paths = [r["path"] for r in UploadReloginThenImport401Handler.requests]
                assert paths.count("/api/pages/import") == 1
                import_auths = [r["auth"] for r in UploadReloginThenImport401Handler.requests if r["path"] == "/api/pages/import"]
                assert import_auths == [f"Bearer {FRESH_TOKEN}"]
        finally:
            server.shutdown()
            server.server_close()

    def test_upload_markdown_dry_run_reports_duplicate_without_import(self):
        server = serve_upload_mock()
        UploadHandler.duplicate_before_upload = True
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}")
                md = tmp_root / "INTRODUCTION.md"
                md.write_text("# Sample Runbook\n", encoding="utf-8")
                result = run_pwsh([
                    "-File", str(UPLOAD_SCRIPT),
                    "-MarkdownPath", str(md),
                    "-Title", "Sample-Runbook",
                    "-SpaceSlug", "docs",
                    "-ParentTitle", "Guides",
                    "-DryRun",
                    "-RepoRoot", str(tmp_root),
                    "-Json",
                ], timeout=60)
                assert result.returncode == 0, result.stderr + result.stdout
                receipt = json.loads(result.stdout)
                assert receipt["status"] == "dry-run"
                assert receipt["duplicateWouldBlock"] is True
                paths = [r["path"] for r in UploadHandler.requests]
                assert "/api/pages/import" not in paths
        finally:
            server.shutdown()
            server.server_close()

    def test_upload_markdown_replace_existing_updates_without_import(self):
        server = serve_upload_mock()
        UploadHandler.duplicate_before_upload = True
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}")
                md = tmp_root / "INTRODUCTION.md"
                md.write_text("# Sample Runbook\n\nSample Runbook는 Docmost automation 테스트입니다.\n\nWindows DPAPI\n", encoding="utf-8")
                result = run_pwsh([
                    "-File", str(UPLOAD_SCRIPT),
                    "-MarkdownPath", str(md),
                    "-Title", "Sample-Runbook",
                    "-SpaceSlug", "docs",
                    "-ParentTitle", "Guides",
                    "-VerifyText", "Sample Runbook는 Docmost automation", "DPAPI",
                    "-ReplaceExisting",
                    "-RepoRoot", str(tmp_root),
                    "-Json",
                ], timeout=60)
                assert result.returncode == 0, result.stderr + result.stdout
                receipt = json.loads(result.stdout)
                assert receipt["status"] == "updated"
                assert receipt["pageId"] == "existing-1"
                paths = [r["path"] for r in UploadHandler.requests]
                assert "/api/pages/update" in paths
                assert "/api/pages/import" not in paths
        finally:
            server.shutdown()
            server.server_close()

    def test_upload_markdown_replace_existing_refuses_rich_page_by_default(self):
        server = serve_upload_mock()
        UploadHandler.duplicate_before_upload = True
        UploadHandler.rich_existing_before_upload = True
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}")
                md = tmp_root / "INTRODUCTION.md"
                md.write_text("# Sample Runbook\n\nReplacement text\n", encoding="utf-8")
                result = run_pwsh([
                    "-File", str(UPLOAD_SCRIPT),
                    "-MarkdownPath", str(md),
                    "-Title", "Sample-Runbook",
                    "-SpaceSlug", "docs",
                    "-ParentTitle", "Guides",
                    "-ReplaceExisting",
                    "-RepoRoot", str(tmp_root),
                    "-Json",
                ], timeout=60)
                combined = result.stdout + result.stderr
                assert TOKEN not in combined, "token must never be printed"
                assert result.returncode != 0, "rich existing page should not be Markdown-replaced by default"
                assert "refusing Markdown replace" in combined
                assert not any(r["path"] == "/api/pages/update" for r in UploadHandler.requests)
        finally:
            server.shutdown()
            server.server_close()

    def test_local_image_helpers_parse_markdown_and_obsidian_refs(self):
        sys.path.insert(0, str(REPO / "poc"))
        from docmost_md_upload import collect_local_image_refs, plan_local_images, rewrite_markdown_local_images

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            note_dir = root / "notes"
            note_dir.mkdir()
            img_rel = note_dir / "local.png"
            img_rel.write_bytes(b"png-local")
            img_vault = root / "Pasted image demo.png"
            img_vault.write_bytes(b"png-vault")
            md_path = note_dir / "doc.md"
            md = (
                "# Sample Runbook\n\n"
                "![local](./local.png)\n\n"
                "![[Pasted image demo.png]]\n\n"
                "![remote](https://example.com/a.png)\n\n"
                "![](/api/files/already/image.png)\n"
            )
            md_path.write_text(md, encoding="utf-8")

            refs = collect_local_image_refs(md)
            assert [r.kind for r in refs] == ["markdown", "obsidian"]
            plan = plan_local_images(md, md_path, image_roots=[root])
            assert plan["uniqueFileCount"] == 2
            assert plan["missing"] == []
            rewritten = rewrite_markdown_local_images(
                md,
                md_path,
                {
                    str(img_rel.resolve()): "/api/files/f1/local.png",
                    str(img_vault.resolve()): "/api/files/f2/Pasted_image_demo.png",
                },
                image_roots=[root],
            )
            assert "![local](/api/files/f1/local.png)" in rewritten
            assert "![Pasted image demo.png](/api/files/f2/Pasted_image_demo.png)" in rewritten
            assert "https://example.com/a.png" in rewritten
            assert "/api/files/already/image.png" in rewritten
            assert "![[" not in rewritten

    def test_upload_markdown_uploads_local_and_obsidian_images(self):
        server = serve_upload_mock()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}")
                note_dir = tmp_root / "notes"
                note_dir.mkdir()
                (note_dir / "local.png").write_bytes(b"png-local")
                (tmp_root / "Pasted image demo.png").write_bytes(b"png-vault")
                md = note_dir / "INTRODUCTION.md"
                md.write_text(
                    "# Sample Runbook\n\n"
                    "Sample Runbook는 Docmost automation 테스트입니다.\n\n"
                    "![local](./local.png)\n\n"
                    "![[Pasted image demo.png]]\n",
                    encoding="utf-8",
                )
                result = run_pwsh([
                    "-File", str(UPLOAD_SCRIPT),
                    "-MarkdownPath", str(md),
                    "-Title", "Sample-Runbook",
                    "-SpaceSlug", "docs",
                    "-ParentTitle", "Guides",
                    "-UploadLocalImages",
                    "-ImageRoot", str(tmp_root),
                    "-RepoRoot", str(tmp_root),
                    "-Json",
                ], timeout=60)
                combined = result.stdout + result.stderr
                assert TOKEN not in combined, "token must never be printed"
                assert result.returncode == 0, combined
                receipt = json.loads(result.stdout)
                assert receipt["status"] == "uploaded"
                assert receipt["uploadLocalImages"] is True
                assert receipt["localImages"]["uniqueFileCount"] == 2
                assert len(receipt["localImages"]["uploaded"]) == 2
                paths = [r["path"] for r in UploadHandler.requests]
                assert paths.count("/api/files/upload") == 2
                assert "/api/pages/import" in paths
                assert any(
                    r["path"] == "/api/pages/update"
                    and isinstance(r.get("body"), dict)
                    and "/api/files/" in str(r["body"].get("content", ""))
                    for r in UploadHandler.requests
                )
        finally:
            server.shutdown()
            server.server_close()

    def test_upload_markdown_dry_run_reports_local_image_plan(self):
        server = serve_upload_mock()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}")
                md = tmp_root / "INTRODUCTION.md"
                md.write_text("# Sample Runbook\n\n![[missing.png]]\n", encoding="utf-8")
                result = run_pwsh([
                    "-File", str(UPLOAD_SCRIPT),
                    "-MarkdownPath", str(md),
                    "-Title", "Sample-Runbook",
                    "-SpaceSlug", "docs",
                    "-ParentTitle", "Guides",
                    "-UploadLocalImages",
                    "-DryRun",
                    "-RepoRoot", str(tmp_root),
                    "-Json",
                ], timeout=60)
                assert result.returncode == 0, result.stderr + result.stdout
                receipt = json.loads(result.stdout)
                assert receipt["status"] == "dry-run"
                assert receipt["localImages"]["missing"][0]["raw"] == "missing.png"
                assert "/api/files/upload" not in [r["path"] for r in UploadHandler.requests]
                assert "/api/pages/import" not in [r["path"] for r in UploadHandler.requests]
        finally:
            server.shutdown()
            server.server_close()

    def test_agent_wrapper_status_redacts_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            write_session(tmp_root, "http://127.0.0.1:1")
            result = run_pwsh([
                "-File", str(AGENT_SCRIPT),
                "-Action", "Status",
                "-RepoRoot", str(tmp_root),
                "-Json",
            ])
            combined = result.stdout + result.stderr
            assert result.returncode == 0, combined
            assert TOKEN not in combined, "agent status must not print the token"
            payload = json.loads(result.stdout)
            assert payload["status"] == "ready"
            assert payload["tokenPresent"] is True

    def test_agent_status_keeps_legacy_session_token_only_cache_usable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            write_session(tmp_root, "http://127.0.0.1:1")
            result = run_pwsh([
                "-File", str(AGENT_SCRIPT),
                "-Action", "Status",
                "-RepoRoot", str(tmp_root),
                "-Json",
            ])
            combined = result.stdout + result.stderr
            assert result.returncode == 0, combined
            assert TOKEN not in combined, "legacy status must not print cached token"
            payload = json.loads(result.stdout)
            assert payload["status"] == "ready"
            assert payload["tokenPresent"] is True
            assert payload["credentialCache"] == "missing"
            assert payload["credentialCacheHasPassword"] is False

    def test_agent_status_does_not_read_session_when_credential_cache_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            write_session(tmp_root, "http://127.0.0.1:1")
            result = run_pwsh([
                "-File", str(AGENT_SCRIPT),
                "-Action", "Status",
                "-RepoRoot", str(tmp_root),
                "-Json",
            ], env={"DOCMOST_DISABLE_CREDENTIAL_CACHE": "1"})
            combined = result.stdout + result.stderr
            assert result.returncode == 0, combined
            assert TOKEN not in combined, "disabled status must not read or print cached token"
            payload = json.loads(result.stdout)
            assert payload["status"] == "credential-cache-disabled"
            assert payload["credentialCache"] == "disabled"
            assert payload["tokenPresent"] is False

    def test_json_link_update_preserves_existing_links_and_updates_with_json(self):
        server = serve_link_mock()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}")
                links_json = tmp_root / "links.json"
                links_json.write_text(json.dumps({
                    "pageId": LinkJsonHandler.page_id,
                    "sections": {
                        "Related documents": [
                            {"title": "Sample-Runbook", "url": "http://example.local/sample-runbook"}
                        ],
                        "Tooling": [
                            {"title": "Example Tool", "url": "http://example.local/example-tool"}
                        ],
                    },
                }, ensure_ascii=False), encoding="utf-8")

                result = run_pwsh([
                    "-File", str(LINK_SCRIPT),
                    "-LinksJson", str(links_json),
                    "-RepoRoot", str(tmp_root),
                    "-Json",
                ], timeout=60)
                combined = result.stdout + result.stderr
                assert TOKEN not in combined, "token must never be printed"
                assert result.returncode == 0, combined
                receipt = json.loads(result.stdout)
                assert receipt["status"] == "updated"
                assert receipt["appendedCount"] == 2
                assert receipt["preservedExistingLinks"] is True
                assert receipt["verifiedAfterUpdate"] is True

                update_requests = [r for r in LinkJsonHandler.requests if r["path"] == "/api/pages/update"]
                assert len(update_requests) == 1
                update_body = update_requests[0]["body"]
                assert update_body["format"] == "json"
                assert update_body["operation"] == "replace"
                assert isinstance(update_body["content"], dict), "existing page update must not Markdown round-trip"

                refs = set(collect_test_links(LinkJsonHandler.page_doc))
                assert ("Existing AI note", "http://example.local/old-ai") in refs
                assert ("Existing tool", "http://example.local/old-tool") in refs
                assert ("Sample-Runbook", "http://example.local/sample-runbook") in refs
                assert ("Example Tool", "http://example.local/example-tool") in refs
        finally:
            server.shutdown()
            server.server_close()

    def test_json_link_update_dry_run_does_not_call_update(self):
        server = serve_link_mock()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                write_session(tmp_root, f"http://127.0.0.1:{server.server_port}")
                links_json = tmp_root / "links.json"
                links_json.write_text(json.dumps({
                    "pageId": LinkJsonHandler.page_id,
                    "sections": {
                        "Related documents": [
                            {"title": "Sample-Runbook", "url": "http://example.local/sample-runbook"}
                        ]
                    },
                }, ensure_ascii=False), encoding="utf-8")
                result = run_pwsh([
                    "-File", str(LINK_SCRIPT),
                    "-LinksJson", str(links_json),
                    "-RepoRoot", str(tmp_root),
                    "-DryRun",
                    "-Json",
                ], timeout=60)
                assert result.returncode == 0, result.stderr + result.stdout
                receipt = json.loads(result.stdout)
                assert receipt["status"] == "dry-run"
                assert receipt["appendedCount"] == 1
                assert not any(r["path"] == "/api/pages/update" for r in LinkJsonHandler.requests)
        finally:
            server.shutdown()
            server.server_close()

    def test_distribution_package_excludes_runtime_secrets_and_includes_wrappers(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "dist"
            result = run_pwsh([
                "-File", str(AGENT_SCRIPT),
                "-Action", "NewPackage",
                "-Version", "test",
                "-OutDir", str(out_dir),
                "-RepoRoot", str(REPO),
                "-Json",
            ], timeout=60)
            assert result.returncode == 0, result.stderr + result.stdout
            receipt = json.loads(result.stdout)
            package_dir = Path(receipt["packageDir"])
            zip_path = Path(receipt["zipPath"])
            assert package_dir.exists()
            assert zip_path.exists()
            assert (package_dir / "Docmost-First-Login.cmd").exists()
            assert (package_dir / "poc" / "Docmost-Agent.ps1").exists()
            assert (package_dir / "poc" / "Add-DocmostPageLinks.ps1").exists()
            assert (package_dir / "poc" / "Docmost-CredentialCache.ps1").exists()
            assert (package_dir / "poc" / "Refresh-DocmostSession.ps1").exists()
            assert (package_dir / "poc" / "docmost_auth.py").exists()
            assert (package_dir / "poc" / "AGENT_QUICKSTART.md").exists()
            assert (package_dir / "bin" / "docmost-agent.js").exists()
            assert (package_dir / "README.md").exists()
            assert (package_dir / "LICENSE").exists()
            assert (package_dir / "manifest.json").exists()
            assert not (package_dir / ".poc").exists(), ".poc runtime state must not be packaged"

            names = [str(p.relative_to(package_dir)).replace("\\", "/") for p in package_dir.rglob("*") if p.is_file()]
            assert "Docmost-First-Login.cmd" in names
            assert "poc/Docmost-Agent.ps1" in names
            assert "poc/Refresh-DocmostSession.ps1" in names
            assert "poc/docmost_auth.py" in names
            assert "bin/docmost-agent.js" in names
            assert "poc/examples/docmost-links.example.json" in names
            assert "poc/examples/ai-sw-links.json" not in names
            assert "poc/examples/plane-glider-links.json" not in names
            assert all("session.json" not in name for name in names)
            assert all("credentials.dpapi.json" not in name for name in names)
            assert all("search-results" not in name for name in names)
            combined_text = "\n".join(
                p.read_text(encoding="utf-8-sig", errors="ignore")
                for p in package_dir.rglob("*")
                if p.is_file() and p.suffix.lower() in {".cmd", ".ps1", ".py", ".md", ".json"}
            )
            assert "private.example.invalid" not in combined_text
            assert "X:\\private-path" not in combined_text
            assert "Y:\\private-path" not in combined_text
            assert TOKEN not in combined_text

            with zipfile.ZipFile(zip_path) as zf:
                zip_names = zf.namelist()
            assert any(name.endswith("Docmost-First-Login.cmd") for name in zip_names)
            assert any(name.endswith("poc/Docmost-Agent.ps1") for name in zip_names)
            assert any(name.endswith("poc/Refresh-DocmostSession.ps1") for name in zip_names)
            assert not any("/.poc/" in name or name.endswith("session.json") for name in zip_names)
            assert not any(name.endswith("credentials.dpapi.json") for name in zip_names)

if __name__ == "__main__":
    unittest.main()
