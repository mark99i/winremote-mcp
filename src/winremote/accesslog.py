"""Informative HTTP access logs: timestamp, client, tool name, status and duration."""

from __future__ import annotations

import json
import logging
import sys
import time
from typing import Any

logger = logging.getLogger("winremote.access")

_MCP_PATHS = frozenset({"/mcp"})


def setup_access_logging(stream=None) -> None:
    """Configure the access logger to print timestamped lines to stdout."""
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler(stream or sys.stdout)
        handler.setFormatter(logging.Formatter("%(asctime)s\t%(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
        logger.addHandler(handler)


def describe_request(method: str, path: str, body: bytes = b"") -> str:
    """Return a short label for a request: ``tool=Shell``, ``method=tools/list`` or ``""``."""
    base = path.rstrip("/") or "/"
    if base in _MCP_PATHS and method.upper() == "POST" and body:
        try:
            payload = json.loads(body.decode("utf-8", "replace"))
        except Exception:
            payload = None
        items = payload if isinstance(payload, list) else [payload] if payload is not None else []
        tools: list[str] = []
        methods: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rpc_method = item.get("method")
            if isinstance(rpc_method, str):
                methods.append(rpc_method)
            if rpc_method == "tools/call":
                params = item.get("params")
                if isinstance(params, dict) and isinstance(params.get("name"), str):
                    tools.append(params["name"])
        if tools:
            return "tool=" + ",".join(tools)
        if methods:
            return "method=" + ",".join(methods)
    return ""


def _client_label(scope: dict[str, Any]) -> str:
    client = scope.get("client") or ()
    if len(client) >= 2 and client[0]:
        return f"{client[0]}:{client[1]}"
    if len(client) == 1 and client[0]:
        return str(client[0])
    return "-"


class AccessLogMiddleware:
    """ASGI middleware emitting one informative access line per HTTP request.

    For ``POST /mcp`` the JSON-RPC body is inspected (and replayed unchanged to
    the downstream app) to report the invoked tool name. Uvicorn's own access
    log is disabled by the server when this middleware is active, so the console
    gets a single line with timestamp, client, tool/method, HTTP status and
    duration, e.g.::

        2026-12-30 00:20:15\t192.168.10.7:41504\ttool=Shell\tPOST /mcp\t200\t0.342s
    """

    def __init__(self, app, *, access_logger: logging.Logger | None = None):
        self.app = app
        self.logger = access_logger or logger

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        method = str(scope.get("method", "GET"))
        path = str(scope.get("path", "/"))
        base = path.rstrip("/") or "/"
        buffer_body = method.upper() == "POST" and base in _MCP_PATHS

        body = b""
        queued: list[dict[str, Any]] = []
        if buffer_body:
            chunks: list[bytes] = []
            while True:
                message = await receive()
                if message.get("type") == "http.request":
                    chunks.append(message.get("body", b"") or b"")
                    if not message.get("more_body", False):
                        break
                else:
                    queued.append(message)
                    break
            body = b"".join(chunks)
            replayed = False

            async def replay_receive():
                nonlocal replayed
                if not replayed:
                    replayed = True
                    return {"type": "http.request", "body": body, "more_body": False}
                if queued:
                    return queued.pop(0)
                return await receive()

            downstream_receive = replay_receive
        else:
            downstream_receive = receive

        status_code: int | None = None

        async def send_wrapper(message) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = message.get("status")
            await send(message)

        error_text: str | None = None
        try:
            await self.app(scope, downstream_receive, send_wrapper)
        except Exception as exc:
            error_text = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            elapsed = time.perf_counter() - started
            label = describe_request(method, path, body)
            status = status_code if status_code is not None else (500 if error_text else "?")
            # Fixed-width columns + tabs keep the console output aligned as a table.
            parts = [
                f"{_client_label(scope):<21}",
                f"{label or '-':<26}",
                f"{method.upper()} {path:<12}",
                f"{status:<3}",
                f"{elapsed:.3f}s",
            ]
            if error_text:
                parts.append(f"error={error_text}")
            self.logger.info("\t".join(parts))
