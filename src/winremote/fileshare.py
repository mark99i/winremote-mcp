"""HTTP file transfer URLs for the FileTransfer tool.

Ids live in memory only (6 hours or until the server restarts). Download URLs
stay valid until expiry (HEAD, Range/resume and repeated GETs work); upload URLs
are single-use and are consumed after a successful write. File URLs are
protected by the unguessable uuid4 hex id only (no Bearer auth); the IP
allowlist, when configured, still applies.
"""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import socket
import threading
import time
import uuid
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse

_TTL_SECONDS = 6 * 3600

_LOCK = threading.Lock()
_ITEMS: dict[str, dict] = {}
_LAST_MCP: dict | None = None
_RUNTIME: dict = {"host": "", "port": 8090, "scheme": "http", "transport": "streamable-http"}
_TRUE_VALUES = {"true", "1", "yes", "on"}
_FALSE_VALUES = {"false", "0", "no", "off"}
_HEX = set("0123456789abcdef")


def configure(host: str, port: int, scheme: str = "http", transport: str = "streamable-http") -> None:
    """Remember server bind/transport settings for URL generation and stdio checks."""
    _RUNTIME.update(host=host, port=int(port), scheme=scheme, transport=transport)


def is_http_transport() -> bool:
    return _RUNTIME.get("transport", "streamable-http") == "streamable-http"


def human_bytes(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{int(size)} B" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024
    return f"{n} B"


def parse_sha256(value: object, mode: str) -> tuple[bool, str | None]:
    """Parse the FileTransfer sha256 option.

    Returns (compute_hash, expected_hex): None/'' uses the mode default (off for
    download, on for upload); booleans and true/false-like strings toggle
    hashing; a 64-char hex string is the expected SHA-256 digest.
    """
    if value is None or value == "":
        return mode == "upload", None
    if isinstance(value, bool):
        return value, None
    text = str(value).strip().lower()
    if text in _TRUE_VALUES:
        return True, None
    if text in _FALSE_VALUES:
        return False, None
    if len(text) == 64 and all(ch in _HEX for ch in text):
        return True, text
    raise ValueError(f"sha256 must be true/false or a 64-char hex SHA-256 digest, got {value!r}")


def normalize_path(path: str) -> Path:
    """Expand env vars/~ and require an absolute path; return the full path."""
    expanded = os.path.expandvars(os.path.expanduser(str(path)))
    p = Path(expanded)
    if not p.is_absolute():
        raise ValueError(f"path must be an absolute Windows path (e.g. C:\\Users\\...\\file.bin), got {path!r}")
    return Path(os.path.abspath(p))


def _prune(now: float | None = None) -> None:
    now = time.time() if now is None else now
    with _LOCK:
        for key in [k for k, v in _ITEMS.items() if v["expires"] <= now]:
            _ITEMS.pop(key, None)


def _format_host(ip: str) -> str:
    return f"[{ip}]" if ":" in ip and not ip.startswith("[") else ip


def _local_ip_for(client_ip: str) -> str | None:
    """Local interface IP that OS routing would use to reach *client_ip*."""
    try:
        family = socket.AF_INET6 if ":" in client_ip else socket.AF_INET
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.connect((client_ip, 9))
            return sock.getsockname()[0]
    except OSError:
        return None


def resolve_host() -> str:
    """Pick the local IP from the most recent /mcp request (automatic, no override)."""
    contact = _LAST_MCP or {}
    local_ip = contact.get("local_ip")
    if local_ip and local_ip not in ("0.0.0.0", "::", ""):
        return local_ip
    client_ip = contact.get("client_ip")
    if client_ip:
        routed = _local_ip_for(client_ip)
        if routed:
            return routed
    host = _RUNTIME.get("host") or ""
    if host and host not in ("0.0.0.0", "::", "localhost"):
        return host
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return host or "127.0.0.1"


def url_base() -> str:
    contact = _LAST_MCP or {}
    scheme = contact.get("scheme") or _RUNTIME.get("scheme") or "http"
    port = contact.get("local_port") or _RUNTIME.get("port") or 8090
    return f"{scheme}://{_format_host(resolve_host())}:{port}"


class LastMcpMiddleware:
    """ASGI middleware: remember client/local socket addresses of the latest /mcp request."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        global _LAST_MCP
        if scope.get("type") == "http" and scope.get("path", "").rstrip("/") == "/mcp":
            client = scope.get("client") or (None, None)
            server = scope.get("server") or (None, None)
            _LAST_MCP = {
                "client_ip": client[0],
                "local_ip": server[0],
                "local_port": server[1],
                "scheme": scope.get("scheme") or "http",
            }
        await self.app(scope, receive, send)


def _free_space(directory: Path) -> int:
    probe = directory
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return 0


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_download(path: str, sha256: bool = False, expected_sha256: str | None = None) -> dict:
    """Register a reusable download URL for an existing file."""
    p = normalize_path(path)
    if not p.exists():
        raise FileNotFoundError(f"file not found: {p}")
    if p.is_dir():
        raise IsADirectoryError(f"download path must be a file path, got directory: {p}")
    size = p.stat().st_size
    digest = _sha256_file(p) if sha256 else ""
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError(f"sha256 mismatch: expected {expected_sha256}, got {digest}")
    _prune()
    ident = uuid.uuid4().hex
    expires = time.time() + _TTL_SECONDS
    with _LOCK:
        _ITEMS[ident] = {
            "kind": "dl",
            "path": str(p),
            "filename": p.name,
            "size": size,
            "expires": expires,
        }
    return {
        "id": ident,
        "url": f"{url_base()}/mcp/file-dl/{ident}",
        "path": str(p),
        "filename": p.name,
        "size": size,
        "sha256": digest,
        "expected_sha256": expected_sha256,
        "expires": expires,
    }


def create_upload(path: str, sha256: bool = True, expected_sha256: str | None = None) -> dict:
    """Register a one-time upload URL for a destination file path."""
    p = normalize_path(path)
    if p.exists() and p.is_dir():
        raise IsADirectoryError(f"upload path must be a file path, got directory: {p}")
    compute = bool(sha256) or expected_sha256 is not None
    free = _free_space(p.parent)
    _prune()
    ident = uuid.uuid4().hex
    expires = time.time() + _TTL_SECONDS
    with _LOCK:
        _ITEMS[ident] = {
            "kind": "upl",
            "path": str(p),
            "filename": p.name,
            "sha256": compute,
            "expected_sha256": expected_sha256,
            "expires": expires,
        }
    return {
        "id": ident,
        "url": f"{url_base()}/mcp/file-upl/{ident}",
        "path": str(p),
        "directory": str(p.parent),
        "free": free,
        "sha256": compute,
        "expected_sha256": expected_sha256,
        "expires": expires,
    }


def _peek(ident: str, kind: str) -> dict | None:
    """Return a fresh registry entry of *kind* without consuming it."""
    now = time.time()
    with _LOCK:
        entry = _ITEMS.get(ident)
        if entry is None:
            return None
        if entry["expires"] <= now:
            _ITEMS.pop(ident, None)
            return None
        return entry if entry["kind"] == kind else None


async def download_file(request):
    """GET/HEAD /mcp/file-dl/{id}: stream the file (reusable until expiry)."""
    _prune()
    entry = _peek(request.path_params.get("id", ""), "dl")
    if entry is None:
        return JSONResponse({"error": "unknown or expired id"}, status_code=404)
    path = Path(entry["path"])
    if not path.is_file():
        return JSONResponse({"error": f"source file not found: {path}"}, status_code=404)
    return FileResponse(str(path), filename=entry["filename"], media_type="application/octet-stream")


async def upload_file(request):
    """PUT/POST /mcp/file-upl/{id}: stream raw body to the destination file once."""
    _prune()
    ident = request.path_params.get("id", "")
    entry = _peek(ident, "upl")
    if entry is None:
        return JSONResponse({"error": "unknown, used, or expired id"}, status_code=404)
    dest = Path(entry["path"])
    if dest.exists() and dest.is_dir():
        return JSONResponse({"error": f"upload path must be a file path, got directory: {dest}"}, status_code=400)
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(dest.parent).free
    except OSError as exc:
        return JSONResponse({"error": f"cannot prepare destination folder: {exc}"}, status_code=500)
    declared = request.headers.get("content-length")
    if declared:
        try:
            needed = int(declared)
        except ValueError:
            needed = 0
        if needed > free:
            return JSONResponse(
                {"error": "insufficient disk space", "free": free, "free_human": human_bytes(free), "needed": needed},
                status_code=507,
            )
    part = dest.with_name(dest.name + f".up-{ident}.part")
    hasher = hashlib.sha256() if entry["sha256"] else None
    total = 0
    try:
        with open(part, "wb") as f:
            async for chunk in request.stream():
                if not chunk:
                    continue
                if hasher is not None:
                    hasher.update(chunk)
                total += len(chunk)
                await run_in_threadpool(f.write, chunk)
        expected = entry.get("expected_sha256")
        if expected and hasher is not None and hasher.hexdigest() != expected:
            part.unlink(missing_ok=True)
            return JSONResponse(
                {"error": "sha256 mismatch", "expected": expected, "actual": hasher.hexdigest(), "bytes": total},
                status_code=422,
            )
        os.replace(part, dest)
    except OSError as exc:
        part.unlink(missing_ok=True)
        space = _free_space(dest.parent)
        status = 507 if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)) else 500
        return JSONResponse(
            {"error": f"write failed: {exc}", "free": space, "free_human": human_bytes(space)},
            status_code=status,
        )
    except Exception as exc:
        part.unlink(missing_ok=True)
        return JSONResponse({"error": f"upload failed: {exc}"}, status_code=500)
    with _LOCK:
        _ITEMS.pop(ident, None)  # single-use: consumed only after a successful write
    space = _free_space(dest.parent)
    result = {
        "status": "ok",
        "path": str(dest),
        "bytes": total,
        "free": space,
        "free_human": human_bytes(space),
    }
    if hasher is not None:
        result["sha256"] = hasher.hexdigest()
    return JSONResponse(result)


class FileRoutesMiddleware:
    """Serve /mcp/file-dl/{id} and /mcp/file-upl/{id} before the MCP app.

    FastMCP 2.x mounts the MCP app at /mcp, which would swallow these subpaths
    if they were only registered as custom routes; handling them in middleware
    works for both FastMCP 2.x and 3.x/4.x. It sits innermost (after the
    IP-allowlist and auth middleware), so those still apply.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        for prefix, kind in (("/mcp/file-dl/", "dl"), ("/mcp/file-upl/", "upl")):
            if not path.startswith(prefix):
                continue
            ident = path[len(prefix) :].strip("/")
            if not ident or "/" in ident:
                response = JSONResponse({"error": "not found"}, status_code=404)
            else:
                scope.setdefault("path_params", {})["id"] = ident
                request = Request(scope, receive)
                if kind == "dl" and method in ("GET", "HEAD"):
                    response = await download_file(request)
                elif kind == "upl" and method in ("PUT", "POST"):
                    response = await upload_file(request)
                else:
                    response = JSONResponse({"error": "method not allowed"}, status_code=405)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
