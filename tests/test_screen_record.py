"""Tests for ScreenRecord (capture options, GIF, cursor, save_path, metadata, reconnect)."""

from __future__ import annotations

import base64
import io
import os
import re

import pytest
from fastmcp.exceptions import ToolError
from PIL import Image

from winremote import desktop, recording

_TASK_PREFIX = re.compile(r"^\[task:[^\]]+\]\s*")


def _meta(**overrides):
    meta = {
        "target": "full desktop",
        "region": {"x": 0, "y": 0, "width": 1280, "height": 800},
        "native": {"width": 1280, "height": 800},
        "image": {"width": 800, "height": 500},
        "scale": 0.625,
        "duration": 3.0,
        "requested_duration": 3.0,
        "fps": 5,
        "frames": 15,
        "cursor": True,
        "cursor_frames": 15,
        "gif_frames": 15,
        "gif_bytes": 2048,
        "saved": None,
    }
    meta.update(overrides)
    return meta


def _call_screenrecord(**kwargs):
    from winremote.__main__ import _get_registered_tools

    result = _get_registered_tools()["ScreenRecord"].fn(**kwargs)
    assert isinstance(result, list)
    for item in result:
        if hasattr(item, "text"):
            item.text = _TASK_PREFIX.sub("", item.text, count=1)
    return result


def _text(result) -> str:
    return "\n".join(item.text for item in result if hasattr(item, "text"))


def _image(result) -> Image.Image:
    import mcp.types as types

    image = next(item for item in result if isinstance(item, types.ImageContent))
    return Image.open(io.BytesIO(base64.b64decode(image.data)))


def _fake_grabber(frames, calls):
    class _Grabber:
        def grab(self, bbox=None, all_screens=False):
            calls.append((bbox, all_screens))
            return frames.pop(0).copy()

    return _Grabber()


class TestScreenRecordTool:
    def test_default_full_desktop(self, monkeypatch):
        captured = {}

        def fake_resolve(window, region, monitor):
            captured["resolve"] = (window, region, monitor)
            return (0, 0, 1280, 800), "full desktop"

        def fake_record(**kwargs):
            captured["record"] = kwargs
            return "R0lGODlh", _meta()

        monkeypatch.setattr(desktop, "_resolve_capture_rect", fake_resolve)
        monkeypatch.setattr(recording, "record_screen", fake_record)
        result = _call_screenrecord()
        assert captured["resolve"] == (0, None, 0)
        assert captured["record"] == {
            "duration": 3.0,
            "fps": 5,
            "bbox": (0, 0, 1280, 800),
            "target": "full desktop",
            "max_width": 800,
            "cursor": True,
            "save_path": "",
        }
        assert any(getattr(item, "mime_type", "") == "image/gif" for item in result)
        text = _text(result)
        assert "Recorded 3.00s at 5fps — 15 frames, GIF 2.0KB" in text
        assert "target: full desktop; native 1280x800 → 800x500 (scale 0.625); cursor: yes" in text

    def test_monitor_region_and_options(self, monkeypatch):
        captured = {}

        def fake_resolve(window, region, monitor):
            captured["resolve"] = (window, region, monitor)
            return (10, 20, 110, 120), "region x=10 y=20 w=100 h=100"

        def fake_record(**kwargs):
            captured["record"] = kwargs
            return "R0lGODlh", _meta(
                target=kwargs["target"],
                cursor=False,
                image={"width": 100, "height": 100},
                scale=1.0,
                saved={"path": "C:\\tmp\\rec.gif", "bytes": 2048, "format": "GIF"},
            )

        monkeypatch.setattr(desktop, "_resolve_capture_rect", fake_resolve)
        monkeypatch.setattr(recording, "record_screen", fake_record)
        result = _call_screenrecord(
            duration=1.5,
            fps=12,
            monitor=2,
            region="10,20,100,100",
            max_width=0,
            cursor="false",
            save_path="C:\\tmp\\rec.gif",
        )
        assert captured["resolve"] == (0, (10, 20, 100, 100), 2)
        assert captured["record"]["duration"] == 1.5
        assert captured["record"]["fps"] == 12
        assert captured["record"]["max_width"] == 0
        assert captured["record"]["cursor"] is False
        assert captured["record"]["save_path"] == "C:\\tmp\\rec.gif"
        assert "cursor: no" in _text(result)
        assert "Saved: C:\\tmp\\rec.gif (2048 bytes)" in _text(result)

    def test_window_mode(self, monkeypatch):
        captured = {}

        def fake_resolve(window, region, monitor):
            captured["resolve"] = (window, region, monitor)
            return (50, 60, 350, 260), "window [123] 'Demo'"

        monkeypatch.setattr(desktop, "_resolve_capture_rect", fake_resolve)
        monkeypatch.setattr(
            recording,
            "record_screen",
            lambda **kw: captured.update(record=kw) or ("R0lGODlh", _meta(target=kw["target"])),
        )
        result = _call_screenrecord(window=123, region=None, duration=0.5, fps=2)
        assert captured["resolve"] == (123, None, 0)
        assert captured["record"]["target"] == "window [123] 'Demo'"
        assert "target: window [123] 'Demo'" in _text(result)

    def test_clamps(self, monkeypatch):
        captured = {}

        def fake_resolve(window, region, monitor):
            return (0, 0, 100, 100), "full desktop"

        def fake_record(**kwargs):
            captured.update(kwargs)
            return "R0lGODlh", _meta()

        monkeypatch.setattr(desktop, "_resolve_capture_rect", fake_resolve)
        monkeypatch.setattr(recording, "record_screen", fake_record)
        _call_screenrecord(duration=99, fps=99, max_width=-5)
        assert captured["duration"] == 10.0 and captured["fps"] == 15 and captured["max_width"] == 0
        _call_screenrecord(duration=0.001, fps=0)
        assert captured["duration"] == 0.1 and captured["fps"] == 1

    def test_invalid_region_string(self, monkeypatch):
        called = []
        monkeypatch.setattr(desktop, "_resolve_capture_rect", lambda *a: called.append(a))
        with pytest.raises(ToolError, match=r"region must be \[x, y, w, h\]"):
            _call_screenrecord(region="1,2,3")
        assert called == []

    def test_error_without_reconnect(self, monkeypatch):
        from winremote import __main__

        monkeypatch.setattr(desktop, "_resolve_capture_rect", lambda *a: ((0, 0, 100, 100), "full desktop"))
        monkeypatch.setattr(recording, "record_screen", lambda **kw: (_ for _ in ()).throw(RuntimeError("grab failed")))
        monkeypatch.setattr(__main__, "_ensure_session_connected", lambda force=False: "No user session found")
        with pytest.raises(ToolError, match="ScreenRecord error: grab failed"):
            _call_screenrecord()

    def test_retry_after_reconnect(self, monkeypatch):
        from winremote import __main__

        calls = []

        def fake_record(**kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("grab failed")
            return "R0lGODlh", _meta()

        monkeypatch.setattr(desktop, "_resolve_capture_rect", lambda *a: ((0, 0, 100, 100), "full desktop"))
        monkeypatch.setattr(recording, "record_screen", fake_record)
        monkeypatch.setattr(__main__, "_ensure_session_connected", lambda force=False: None)
        result = _call_screenrecord()
        assert len(calls) == 2 and "Recorded" in _text(result)

    def test_retry_failure_mentions_reconnect(self, monkeypatch):
        from winremote import __main__

        def fake_record(**kwargs):
            raise RuntimeError("still broken")

        monkeypatch.setattr(desktop, "_resolve_capture_rect", lambda *a: ((0, 0, 100, 100), "full desktop"))
        monkeypatch.setattr(recording, "record_screen", fake_record)
        monkeypatch.setattr(__main__, "_ensure_session_connected", lambda force=False: None)
        with pytest.raises(ToolError, match=r"ScreenRecord error \(after session reconnect\): still broken"):
            _call_screenrecord()


class TestCaptureResolver:
    def test_full_monitor_region_and_conflict(self, monkeypatch):
        monkeypatch.setattr(desktop, "_virtual_screen_rect", lambda: (0, 0, 3840, 1080))
        monkeypatch.setattr(desktop, "_get_monitor_bbox", lambda monitor: (1920, 0, 3840, 1080))
        assert desktop._resolve_capture_rect(0, None, 0) == ((0, 0, 3840, 1080), "full desktop")
        assert desktop._resolve_capture_rect(0, None, 2) == ((1920, 0, 3840, 1080), "monitor 2")
        assert desktop._resolve_capture_rect(0, (100, 100, 200, 200), 0) == (
            (100, 100, 300, 300),
            "region x=100 y=100 w=200 h=200",
        )
        with pytest.raises(ValueError, match="either 'window' or 'region'"):
            desktop._resolve_capture_rect(123, (0, 0, 10, 10), 0)


class TestRecording:
    def test_gif_frames_and_metadata(self, monkeypatch):
        calls = []
        frames = [Image.new("RGB", (100, 50), (i * 40, 10, 20)) for i in range(3)]
        monkeypatch.setattr(recording, "ImageGrab", _fake_grabber(frames, calls))
        b64, meta = recording.record_screen(
            duration=0.3,
            fps=10,
            bbox=(0, 0, 100, 50),
            target="region x=0 y=0 w=100 h=50",
            max_width=0,
            cursor=False,
        )
        assert len(calls) == 3 and all(c == ((0, 0, 100, 50), True) for c in calls)
        gif = base64.b64decode(b64)
        assert meta["gif_bytes"] == len(gif)
        assert meta["target"] == "region x=0 y=0 w=100 h=50"
        assert meta["region"] == {"x": 0, "y": 0, "width": 100, "height": 50}
        assert meta["native"] == {"width": 100, "height": 50}
        assert meta["image"] == {"width": 100, "height": 50}
        assert meta["scale"] == 1.0 and meta["frames"] == 3 and meta["gif_frames"] == 3
        assert meta["cursor"] is False and meta["cursor_frames"] == 0
        assert meta["saved"] is None
        img = Image.open(io.BytesIO(gif))
        assert img.format == "GIF" and img.size == (100, 50) and img.n_frames == 3

    def test_minimum_one_frame(self, monkeypatch):
        calls = []
        frames = [Image.new("RGB", (20, 10), (0, 0, 0))]
        monkeypatch.setattr(recording, "ImageGrab", _fake_grabber(frames, calls))
        _, meta = recording.record_screen(duration=0.1, fps=1, cursor=False)
        assert meta["frames"] == 1
        assert meta["duration"] == 1.0 and meta["requested_duration"] == 0.1
        assert isinstance(meta["elapsed"], float)

    def test_resize_and_cursor_overlay(self, monkeypatch):
        calls = []
        frames = [Image.new("RGB", (200, 100), (0, 0, 0)) for _ in range(2)]
        monkeypatch.setattr(recording, "ImageGrab", _fake_grabber(frames, calls))
        monkeypatch.setattr(recording, "_cursor_pos", lambda: (20, 10))
        b64, meta = recording.record_screen(
            duration=0.2,
            fps=10,
            bbox=(0, 0, 200, 100),
            max_width=100,
            cursor=True,
        )
        assert meta["image"] == {"width": 100, "height": 50}
        assert meta["scale"] == 0.5 and meta["frames"] == 2
        assert meta["cursor"] is True and meta["cursor_frames"] == 2
        img = Image.open(io.BytesIO(base64.b64decode(b64)))
        assert img.size == (100, 50)
        img.seek(0)
        frame = img.convert("RGB")
        # Cursor drawn at output (10,5); its white body is around (12,10).
        assert frame.getpixel((12, 10)) != (0, 0, 0)

    def test_cursor_outside_region_not_drawn(self, monkeypatch):
        calls = []
        frames = [Image.new("RGB", (100, 50), (0, 0, 0)) for _ in range(2)]
        monkeypatch.setattr(recording, "ImageGrab", _fake_grabber(frames, calls))
        monkeypatch.setattr(recording, "_cursor_pos", lambda: (500, 500))
        _, meta = recording.record_screen(duration=0.2, fps=10, bbox=(0, 0, 100, 50), cursor=True)
        assert meta["cursor_frames"] == 0

    def test_draw_cursor(self):
        img = Image.new("RGB", (40, 40), (0, 0, 0))
        recording._draw_cursor(img, 5, 5)
        # White arrow body inside the outline.
        assert img.getpixel((7, 10)) == (255, 255, 255)
        assert img.getpixel((5, 10)) == (0, 0, 0)

    def test_save_gif_variants(self, tmp_path):
        data = b"GIF89a-test"
        # File without extension -> .gif appended/replaced
        saved = recording._save_gif(data, str(tmp_path / "rec"))
        assert saved["path"] == str(tmp_path / "rec.gif")
        assert (tmp_path / "rec.gif").read_bytes() == data
        assert saved["bytes"] == len(data) and saved["format"] == "GIF"
        # Wrong extension normalized to .gif
        saved2 = recording._save_gif(data, str(tmp_path / "clip.png"))
        assert saved2["path"] == str(tmp_path / "clip.gif")
        # trailing slash -> timestamped file inside (dir created)
        saved3 = recording._save_gif(data, str(tmp_path / "out") + os.sep)
        assert saved3["path"].startswith(str(tmp_path / "out") + os.sep)
        assert re.search(r"screenrecord-\d{8}-\d{6}\.gif$", saved3["path"])
        assert os.path.getsize(saved3["path"]) == len(data)
        # existing directory -> timestamped file inside
        saved4 = recording._save_gif(data, str(tmp_path))
        assert re.search(r"screenrecord-\d{8}-\d{6}\.gif$", saved4["path"])
        assert recording._save_gif(data, "") is None

    def test_record_screen_with_save_path(self, monkeypatch, tmp_path):
        calls = []
        frames = [Image.new("RGB", (20, 10), (0, 0, 0))]
        monkeypatch.setattr(recording, "ImageGrab", _fake_grabber(frames, calls))
        b64, meta = recording.record_screen(duration=0.1, fps=1, cursor=False, save_path=str(tmp_path / "rec"))
        assert meta["saved"]["path"] == str(tmp_path / "rec.gif")
        assert (tmp_path / "rec.gif").read_bytes() == base64.b64decode(b64)
        assert meta["saved"]["bytes"] == meta["gif_bytes"]

    def test_format_summary(self):
        text = recording.format_summary(_meta(saved={"path": "C:\\tmp\\rec.gif", "bytes": 2048, "format": "GIF"}))
        assert "Recorded 3.00s at 5fps — 15 frames, GIF 2.0KB" in text
        assert "native 1280x800 → 800x500 (scale 0.625); cursor: yes" in text
        assert "Saved: C:\\tmp\\rec.gif (2048 bytes)" in text
        assert "Saved:" not in recording.format_summary(_meta())

    def test_format_summary_collapsed_frames_plural_and_requested(self):
        text = recording.format_summary(_meta(frames=3, gif_frames=1, duration=0.5, requested_duration=0.3))
        assert "Recorded 0.50s (requested 0.30s) at 5fps — 3 captured → 1 GIF frame, GIF 2.0KB" in text
        one = recording.format_summary(_meta(frames=1, gif_frames=1, duration=1.0, requested_duration=0.1))
        assert "1 frame, GIF" in one and "1 frames" not in one


def test_tool_description_covers_new_options():
    from winremote.__main__ import ScreenRecord

    doc = (ScreenRecord.__doc__ or "").lower()
    for needle in ("monitor", "window", "region", "max_width", "cursor", "save_path", "gif"):
        assert needle in doc, f"ScreenRecord description missing {needle!r}"
