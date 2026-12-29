"""Tests for informative access-log middleware (timestamp + tool name)."""

from __future__ import annotations

import asyncio
import io
import json
import re

import pytest

from winremote.accesslog import AccessLogMiddleware, describe_request, logger, setup_access_logging


def _run(coro):
    return asyncio.run(coro)


class _FakeLogger:
    def __init__(self):
        self.lines = []

    def info(self, message, *args, **kwargs):
        self.lines.append(message % args if args else message)


def _scope(method="POST", path="/mcp", client=("192.168.10.7", 41504)):
    return {"type": "http", "method": method, "path": path, "client": client}


def _receive_chunks(chunks):
    items = list(chunks)

    async def receive():
        if items:
            body, more = items.pop(0)
            return {"type": "http.request", "body": body, "more_body": more}
        return {"type": "http.disconnect"}

    return receive


def _collector_send():
    sent = []

    async def send(message):
        sent.append(message)

    return sent, send


class TestDescribeRequest:
    def test_tool_call(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "Shell"}}).encode()
        assert describe_request("POST", "/mcp", body) == "tool=Shell"

    def test_tool_call_trailing_slash(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "Snapshot"}}).encode()
        assert describe_request("POST", "/mcp/", body) == "tool=Snapshot"

    def test_batch_tools(self):
        body = json.dumps(
            [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "Shell"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "Ping"}},
            ]
        ).encode()
        assert describe_request("POST", "/mcp", body) == "tool=Shell,Ping"

    def test_other_methods(self):
        for method in ("tools/list", "initialize", "notifications/initialized"):
            body = json.dumps({"jsonrpc": "2.0", "method": method}).encode()
            assert describe_request("POST", "/mcp", body) == f"method={method}"

    def test_non_mcp_or_empty(self):
        assert describe_request("GET", "/health", b"") == ""
        assert describe_request("POST", "/mcp", b"") == ""
        assert describe_request("POST", "/mcp", b"not-json") == ""


class TestAccessLogMiddleware:
    def test_tool_call_logged_and_body_replayed(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "Shell"}}).encode()
        received = {}

        async def app(scope, receive, send):
            parts = []
            while True:
                message = await receive()
                parts.append(message.get("body", b""))
                if not message.get("more_body", False):
                    break
            received["body"] = b"".join(parts)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}", "more_body": False})

        fake = _FakeLogger()
        sent, send = _collector_send()
        receive = _receive_chunks([(body[:10], True), (body[10:], False)])
        _run(AccessLogMiddleware(app, access_logger=fake)(_scope(), receive, send))
        assert received["body"] == body
        assert sent[0]["status"] == 200
        assert len(fake.lines) == 1
        line = fake.lines[0]
        assert "\t" in line
        assert re.fullmatch(
            r"192\.168\.10\.7:41504\s+tool=Shell\s+POST /mcp\s+200\s+\d+\.\d{3}s",
            line,
        ), line

    def test_tools_list_logged_as_method(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()

        async def app(scope, receive, send):
            await receive()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}", "more_body": False})

        fake = _FakeLogger()
        _, send = _collector_send()
        _run(AccessLogMiddleware(app, access_logger=fake)(_scope(), _receive_chunks([(body, False)]), send))
        assert "method=tools/list" in fake.lines[0]
        assert "\t" in fake.lines[0] and "POST /mcp" in fake.lines[0] and "200" in fake.lines[0]

    def test_non_mcp_request_logged(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok", "more_body": False})

        fake = _FakeLogger()
        _, send = _collector_send()
        _run(AccessLogMiddleware(app, access_logger=fake)(_scope("GET", "/health"), _receive_chunks([]), send))
        assert "\t" in fake.lines[0]
        assert re.fullmatch(r"192\.168\.10\.7:41504\s+-\s+GET /health\s+200\s+\d+\.\d{3}s", fake.lines[0])

    def test_error_logged_and_reraised(self):
        async def app(scope, receive, send):
            raise RuntimeError("boom")

        fake = _FakeLogger()
        _, send = _collector_send()
        with pytest.raises(RuntimeError, match="boom"):
            _run(AccessLogMiddleware(app, access_logger=fake)(_scope(), _receive_chunks([]), send))
        line = fake.lines[0]
        assert "500" in line and "error=RuntimeError: boom" in line


def test_setup_access_logging_formats_timestamp():
    stream = io.StringIO()
    old_handlers = list(logger.handlers)
    old_propagate = logger.propagate
    old_level = logger.level
    try:
        logger.handlers.clear()
        setup_access_logging(stream)
        logger.info("192.168.10.7:1\ttool=Shell\tPOST /mcp\t200\t0.010s")
        out = stream.getvalue()
        assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\t", out), out
        assert "192.168.10.7:1\ttool=Shell\tPOST /mcp\t200\t0.010s\n" in out, out
    finally:
        logger.handlers.clear()
        logger.handlers.extend(old_handlers)
        logger.propagate = old_propagate
        logger.setLevel(old_level)
