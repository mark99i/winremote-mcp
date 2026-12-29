"""Unit tests for FileTransfer: registry, URL/IP selection, HTTP routes, auth."""

from __future__ import annotations

import asyncio
import errno
import hashlib
import time

import pytest
from fastmcp.exceptions import ToolError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

import winremote.fileshare as fs
from winremote import __main__ as main
from winremote.auth import AuthKeyMiddleware
from winremote.security import IPAllowlistMiddleware, parse_ip_allowlist
from winremote.taskmanager import TOOL_CATEGORIES, ToolCategory
from winremote.tiers import TOOL_TIERS

CONTACT = {"client_ip": "192.168.10.7", "local_ip": "192.168.15.33", "local_port": 8090, "scheme": "http"}


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    monkeypatch.setattr(fs, "_ITEMS", {})
    monkeypatch.setattr(fs, "_LAST_MCP", None)
    fs.configure(host="127.0.0.1", port=8090, scheme="http", transport="streamable-http")
    yield


def _contact(monkeypatch, contact=None):
    monkeypatch.setattr(fs, "_LAST_MCP", dict(CONTACT if contact is None else contact))


async def _mcp_ok(request):
    return JSONResponse({"ok": True})


async def _health_ok(request):
    return JSONResponse({"status": "ok"})


def _make_app(auth_key: str | None = None, allowlist: list[str] | None = None):
    middleware = [Middleware(fs.LastMcpMiddleware)]
    if allowlist:
        middleware.append(Middleware(IPAllowlistMiddleware, allowlist=parse_ip_allowlist(allowlist)))
    if auth_key:
        middleware.append(Middleware(AuthKeyMiddleware, auth_key=auth_key))
    return Starlette(
        routes=[
            Route("/mcp", endpoint=_mcp_ok, methods=["POST"]),
            Route("/health", endpoint=_health_ok, methods=["GET"]),
            Route("/mcp/file-dl/{id}", endpoint=fs.download_file, methods=["GET"]),
            Route("/mcp/file-upl/{id}", endpoint=fs.upload_file, methods=["PUT", "POST"]),
        ],
        middleware=middleware,
    )


# ---------------------------------------------------------------------------
# URL / IP selection
# ---------------------------------------------------------------------------


class TestUrlAndIp:
    def test_uses_last_mcp_contact(self, monkeypatch):
        _contact(monkeypatch)
        assert fs.url_base() == "http://192.168.15.33:8090"

    def test_wildcard_local_ip_falls_back_to_route_to_client(self, monkeypatch):
        _contact(
            monkeypatch, {"client_ip": "192.168.10.7", "local_ip": "0.0.0.0", "local_port": 8090, "scheme": "http"}
        )
        monkeypatch.setattr(fs, "_local_ip_for", lambda ip: "10.0.0.5")
        assert fs.url_base() == "http://10.0.0.5:8090"

    def test_no_contact_uses_runtime_host(self, monkeypatch):
        fs.configure(host="192.168.50.5", port=9000, scheme="https")
        assert fs.url_base() == "https://192.168.50.5:9000"

    def test_ipv6_is_bracketed(self, monkeypatch):
        _contact(monkeypatch, {"client_ip": "::1", "local_ip": "fe80::1", "local_port": 8090, "scheme": "https"})
        assert fs.url_base() == "https://[fe80::1]:8090"

    def test_middleware_records_only_mcp_requests(self):
        seen = []

        async def app(scope, receive, send):
            seen.append(scope["path"])
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        mw = fs.LastMcpMiddleware(app)

        def scope(path, client=("192.168.10.7", 5555), server=("192.168.15.33", 8090)):
            return {"type": "http", "path": path, "client": client, "server": server, "scheme": "http"}

        async def run(path, **kwargs):
            await mw(scope(path, **kwargs), None, lambda m: _noop(m))

        asyncio.run(run("/mcp"))
        assert fs._LAST_MCP["client_ip"] == "192.168.10.7"
        assert fs._LAST_MCP["local_ip"] == "192.168.15.33"
        asyncio.run(run("/health", client=("10.1.1.1", 1), server=("10.1.1.2", 80)))
        asyncio.run(run("/mcp/file-dl/abc", client=("10.1.1.1", 1), server=("10.1.1.2", 80)))
        assert fs._LAST_MCP["client_ip"] == "192.168.10.7"
        asyncio.run(run("/mcp/", server=("192.168.15.99", 8091)))
        assert fs._LAST_MCP["local_ip"] == "192.168.15.99"


async def _noop(_message):
    return None


# ---------------------------------------------------------------------------
# FileTransfer tool
# ---------------------------------------------------------------------------


class TestFileTransferTool:
    def test_download_default_no_sha256(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        f = tmp_path / "big file.bin"
        f.write_bytes(b"abc" * 10)
        out = main.FileTransfer(mode="download", path=str(f))
        assert "FileTransfer (download): http://192.168.15.33:8090/mcp/file-dl/" in out
        assert f"source: {f} (30 bytes)" in out
        assert "sha256:" not in out
        assert "single-use: one GET" in out and "(6h) or MCP restart" in out
        assert 'curl -fL -o "big file.bin"' in out
        ident = out.split("/mcp/file-dl/")[1].split()[0]
        entry = fs._ITEMS[ident]
        assert entry["kind"] == "dl" and entry["size"] == 30
        assert entry["expires"] > time.time() + 5 * 3600

    def test_download_sha256_opt_in(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        payload = b"hello sha256"
        f = tmp_path / "f.bin"
        f.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        out = main.FileTransfer(mode="download", path=str(f), sha256="yes")
        assert f"sha256: {digest}" in out
        assert main.FileTransfer(mode="download", path=str(f), sha256=False).count("sha256:") == 0

    def test_download_errors(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        with pytest.raises(ToolError, match="file not found"):
            main.FileTransfer(mode="download", path=str(tmp_path / "missing.bin"))
        with pytest.raises(ToolError, match="download path must be a file path, got directory"):
            main.FileTransfer(mode="download", path=str(tmp_path))

    def test_upload_registration_shows_free_space(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        dest = tmp_path / "newdir" / "file.bin"
        out = main.FileTransfer(mode="upload", path=str(dest))
        assert "FileTransfer (upload): http://192.168.15.33:8090/mcp/file-upl/" in out
        assert "free space:" in out and f"in {dest.parent} (max upload size)" in out
        assert f"destination: {dest} (overwrite; parent dirs created)" in out
        assert "computed while receiving; returned in the PUT/POST response" in out
        assert "single-use: one successful PUT/POST" in out
        assert not dest.exists() and not dest.parent.exists()
        ident = out.split("/mcp/file-upl/")[1].split()[0]
        entry = fs._ITEMS[ident]
        assert entry["kind"] == "upl" and entry["sha256"] is True
        assert entry["expires"] > time.time() + 5 * 3600

    def test_upload_sha256_false_and_errors(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        out = main.FileTransfer(mode="upload", path=str(tmp_path / "f.bin"), sha256=False)
        assert "disabled (sha256=false)" in out
        with pytest.raises(ToolError, match="upload path must be a file path, got directory"):
            main.FileTransfer(mode="upload", path=str(tmp_path))
        with pytest.raises(ToolError, match="path is required"):
            main.FileTransfer(mode="upload", path="")
        with pytest.raises(ToolError, match="mode must be 'download' or 'upload'"):
            main.FileTransfer(mode="move", path=str(tmp_path / "f.bin"))

    def test_stdio_returns_clear_error(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        f = tmp_path / "f.bin"
        f.write_bytes(b"x")
        fs.configure(host="127.0.0.1", port=8090, transport="stdio")
        with pytest.raises(ToolError, match="requires HTTP transport"):
            main.FileTransfer(mode="download", path=str(f))

    def test_tool_registration_tier_and_schema(self):
        from winremote.__main__ import _get_registered_tools

        tool = _get_registered_tools()["FileTransfer"]
        params = set(tool.parameters["properties"])
        assert params == {"mode", "path", "sha256"}
        assert tool.parameters["required"] == ["mode", "path"]
        assert "FileTransfer" in TOOL_TIERS["tier3"]
        assert TOOL_CATEGORIES["FileTransfer"] is ToolCategory.FILE
        paths = [getattr(r, "path", None) for r in main.mcp.http_app(transport="streamable-http").routes]
        assert "/mcp/file-dl/{id}" in paths and "/mcp/file-upl/{id}" in paths


# ---------------------------------------------------------------------------
# HTTP routes
# ---------------------------------------------------------------------------


class TestDownloadRoute:
    def test_download_single_use(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        f = tmp_path / "файл.bin"
        payload = bytes(range(256)) * 4
        f.write_bytes(payload)
        entry = fs.create_download(str(f))
        client = TestClient(_make_app(auth_key="secret"))
        resp = client.get(f"/mcp/file-dl/{entry['id']}")  # no Authorization header
        assert resp.status_code == 200
        assert resp.content == payload
        assert resp.headers["content-type"] == "application/octet-stream"
        assert "attachment" in resp.headers["content-disposition"]
        assert fs._ITEMS == {}
        again = client.get(f"/mcp/file-dl/{entry['id']}")
        assert again.status_code == 404
        assert again.json()["error"] == "unknown, used, or expired id"

    def test_download_missing_source_and_expired(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        f = tmp_path / "gone.bin"
        f.write_bytes(b"x")
        entry = fs.create_download(str(f))
        f.unlink()
        client = TestClient(_make_app())
        resp = client.get(f"/mcp/file-dl/{entry['id']}")
        assert resp.status_code == 404 and "source file not found" in resp.json()["error"]
        f.write_bytes(b"x")
        entry = fs.create_download(str(f))
        fs._ITEMS[entry["id"]]["expires"] = time.time() - 1
        assert client.get(f"/mcp/file-dl/{entry['id']}").status_code == 404
        assert entry["id"] not in fs._ITEMS

    def test_wrong_kind_does_not_consume(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        entry = fs.create_upload(str(tmp_path / "up.bin"))
        client = TestClient(_make_app())
        assert client.get(f"/mcp/file-dl/{entry['id']}").status_code == 404
        assert entry["id"] in fs._ITEMS

    def test_bearer_exempt_but_allowlist_kept(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        f = tmp_path / "f.bin"
        f.write_bytes(b"data")
        entry = fs.create_download(str(f))
        app = _make_app(auth_key="secret", allowlist=["192.168.10.7"])
        ok = TestClient(app, client=("192.168.10.7", 1234))
        assert ok.get(f"/mcp/file-dl/{entry['id']}").status_code == 200  # no Bearer
        assert ok.post("/mcp").status_code == 401
        assert ok.post("/mcp", headers={"Authorization": "Bearer secret"}).status_code == 200
        other = TestClient(app, client=("10.9.9.9", 1234))
        assert other.get(f"/mcp/file-dl/{entry['id']}").status_code == 403  # allowlist still applies
        assert other.get("/health").status_code == 200

    def test_download_records_last_mcp_contact(self, monkeypatch, tmp_path):
        f = tmp_path / "f.bin"
        f.write_bytes(b"x")
        entry = fs.create_download(str(f))
        app = _make_app()
        client = TestClient(app, client=("192.168.10.7", 1234))
        assert client.post("/mcp").status_code == 200
        assert fs._LAST_MCP["client_ip"] == "192.168.10.7"
        assert client.get(f"/mcp/file-dl/{entry['id']}").status_code == 200


class TestUploadRoute:
    def test_upload_put_writes_and_reports_sha_free(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        dest = tmp_path / "nested" / "file.bin"
        payload = b"upload payload" * 100
        digest = hashlib.sha256(payload).hexdigest()
        entry = fs.create_upload(str(dest), sha256=True)
        client = TestClient(_make_app(auth_key="secret"))
        resp = client.put(f"/mcp/file-upl/{entry['id']}", content=payload)  # no Bearer
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok" and body["path"] == str(dest)
        assert body["bytes"] == len(payload) and body["sha256"] == digest
        assert body["free"] > 0 and body["free_human"].endswith(("B", "KB", "MB", "GB", "TB"))
        assert dest.read_bytes() == payload
        assert not list(dest.parent.glob("*.part"))
        assert fs._ITEMS == {}  # single-use entry removed
        assert client.put(f"/mcp/file-upl/{entry['id']}", content=b"again").status_code == 404

    def test_upload_post_sha256_false(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        dest = tmp_path / "f.bin"
        entry = fs.create_upload(str(dest), sha256=False)
        client = TestClient(_make_app())
        resp = client.post(f"/mcp/file-upl/{entry['id']}", content=b"abc")
        assert resp.status_code == 200
        body = resp.json()
        assert "sha256" not in body and body["bytes"] == 3 and body["path"] == str(dest)
        assert dest.read_bytes() == b"abc"

    def test_upload_overwrites_and_keeps_id_on_failure(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        dest = tmp_path / "f.bin"
        dest.write_bytes(b"old")
        entry = fs.create_upload(str(dest))

        async def boom(*args, **kwargs):
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(fs, "run_in_threadpool", boom)
        client = TestClient(_make_app())
        resp = client.put(f"/mcp/file-upl/{entry['id']}", content=b"new-data")
        assert resp.status_code == 507
        assert resp.json()["free_human"]
        assert dest.read_bytes() == b"old"  # not replaced on failure
        assert not list(tmp_path.glob("*.part"))
        assert entry["id"] in fs._ITEMS  # failed attempt is retryable
        monkeypatch.setattr(fs, "run_in_threadpool", run_in_threadpool)
        entry = fs.create_upload(str(dest))
        resp = client.put(f"/mcp/file-upl/{entry['id']}", content=b"new-data")
        assert resp.status_code == 200 and dest.read_bytes() == b"new-data"

    def test_upload_directory_and_insufficient_space(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        dest = tmp_path / "f.bin"
        entry = fs.create_upload(str(dest))
        dest.mkdir()
        client = TestClient(_make_app())
        resp = client.put(f"/mcp/file-upl/{entry['id']}", content=b"x")
        assert resp.status_code == 400 and "must be a file path, got directory" in resp.json()["error"]
        dest.rmdir()
        monkeypatch.setattr(fs.shutil, "disk_usage", lambda p: type("U", (), {"free": 4})())
        entry = fs.create_upload(str(dest))
        resp = client.put(f"/mcp/file-upl/{entry['id']}", content=b"12345")
        assert resp.status_code == 507
        body = resp.json()
        assert body["error"] == "insufficient disk space" and body["needed"] == 5 and body["free"] == 4
        assert entry["id"] in fs._ITEMS

    def test_upload_expired_and_wrong_method(self, monkeypatch, tmp_path):
        _contact(monkeypatch)
        entry = fs.create_upload(str(tmp_path / "f.bin"))
        fs._ITEMS[entry["id"]]["expires"] = time.time() - 1
        client = TestClient(_make_app())
        assert client.put(f"/mcp/file-upl/{entry['id']}", content=b"x").status_code == 404
        entry = fs.create_upload(str(tmp_path / "f2.bin"))
        assert client.get(f"/mcp/file-upl/{entry['id']}").status_code == 405
