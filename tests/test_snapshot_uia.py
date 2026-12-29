"""Unit tests for UIA-based Snapshot interactive elements and Win32 fallback."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import winremote.desktop as desktop
import winremote.uia as uia
from winremote import __main__ as main


def _call_tool(tool_name, **kwargs):
    from winremote.__main__ import _get_registered_tools

    return _get_registered_tools()[tool_name].fn(**kwargs)


def _text(result):
    if isinstance(result, str):
        return result
    return "\n".join(getattr(c, "text", "") for c in result if getattr(c, "text", None))


# ---------------------------------------------------------------------------
# UIA element scan fakes
# ---------------------------------------------------------------------------

CONTROL_TYPES = {
    50000: "Button",
    50004: "Edit",
    50007: "ListItem",
    50008: "List",
    50011: "MenuItem",
    50020: "Text",
    50025: "Custom",
    50032: "Window",
    50033: "Pane",
}


class _Null:
    def __bool__(self):
        return False


class _Elem:
    def __init__(
        self,
        name="",
        ctype=50000,
        *,
        localized="",
        cls="",
        aid="",
        help_text="",
        rect=(0, 0, 10, 10),
        offscreen=0,
        children=(),
    ):
        self.CurrentName = name
        self.CurrentControlType = ctype
        self.CurrentLocalizedControlType = localized
        self.CurrentClassName = cls
        self.CurrentAutomationId = aid
        self.CurrentHelpText = help_text
        self.CurrentIsEnabled = 1
        self.CurrentIsOffscreen = offscreen
        self.CurrentProcessId = 1
        self.CurrentNativeWindowHandle = 0
        self.CurrentAcceleratorKey = ""
        if rect is not None:
            self.CurrentBoundingRectangle = SimpleNamespace(left=rect[0], top=rect[1], right=rect[2], bottom=rect[3])
        self.children = list(children)


class _Walker:
    def __init__(self, first_child, next_sibling):
        self._first = first_child
        self._next = next_sibling

    def GetFirstChildElement(self, element):
        return self._first.get(id(element), _Null())

    def GetNextSiblingElement(self, element):
        return self._next.get(id(element), _Null())


class _Automation:
    def __init__(self, root):
        first, nxt = {}, {}
        stack = [root]
        while stack:
            parent = stack.pop()
            for i, child in enumerate(parent.children):
                if i == 0:
                    first[id(parent)] = child
                else:
                    nxt[id(parent.children[i - 1])] = child
                stack.append(child)
        self.root = root
        self.ControlViewWalker = _Walker(first, nxt)

    def ElementFromHandle(self, handle):
        return self.root


def _patch_uia(monkeypatch, root):
    automation = _Automation(root)

    def create_object(clsid, interface=None):
        return automation

    fake_comtypes = SimpleNamespace(
        COINIT_MULTITHREADED=0,
        CoInitializeEx=lambda flags: None,
        CoUninitialize=lambda: None,
        client=SimpleNamespace(CreateObject=create_object),
    )
    fake_uia = SimpleNamespace(CUIAutomation=object(), IUIAutomation=object())
    monkeypatch.setattr(uia, "_load", lambda: (fake_comtypes, fake_uia, CONTROL_TYPES))
    return automation


def _sample_tree():
    return _Elem(
        "App",
        50032,
        cls="Notepad",
        children=[
            _Elem(
                "OK",
                50000,
                localized="кнопка",
                cls="Button",
                aid="okBtn",
                help_text="Confirm",
                rect=(100, 100, 180, 130),
                children=[_Elem("Nested", 50000, cls="Button", rect=(120, 110, 160, 125))],
            ),
            _Elem("", 50004, localized="поле", cls="Edit", aid="15", rect=(10, 10, 110, 30)),
            _Elem("Hello", 50020, cls="Static", rect=(0, 0, 50, 20)),
            _Elem("Item 1", 50007, cls="ListEntry", rect=(20, 40, 120, 60)),
            _Elem("Sidebar", 50033, cls="#32769", rect=(0, 0, 10, 10)),
            _Elem("Offscreen", 50000, rect=(0, 0, 10, 10), offscreen=1),
            _Elem("Zero", 50000, rect=(5, 5, 5, 5)),
            _Elem("Weird", 50025, cls="CustomCls", rect=(30, 70, 90, 100)),
            _Elem("File", 50011, cls="MenuItem", rect=(0, 0, 40, 20)),
        ],
    )


class TestUiaElementScan:
    def test_scan_filters_and_orders_breadth_first(self, monkeypatch):
        _patch_uia(monkeypatch, _sample_tree())
        items = uia.list_elements(123, limit=50)
        assert items is not None
        assert [(i["name"], i["control_type"], i["depth"]) for i in items] == [
            ("OK", "Button", 1),
            ("", "Edit", 1),
            ("Item 1", "ListItem", 1),
            ("Weird", "Custom", 1),
            ("File", "MenuItem", 1),
            ("Nested", "Button", 2),
        ]
        first = items[0]
        assert first["localized_type"] == "кнопка" and first["class_name"] == "Button"
        assert first["automation_id"] == "okBtn" and first["help_text"] == "Confirm"
        assert first["rect"] == {"x": 100, "y": 100, "width": 80, "height": 30}
        assert uia.last_error() is None

    def test_scan_limit(self, monkeypatch):
        _patch_uia(monkeypatch, _sample_tree())
        items = uia.list_elements(123, limit=2)
        assert [i["name"] for i in items] == ["OK", ""]

    def test_scan_empty_window(self, monkeypatch):
        _patch_uia(monkeypatch, _Elem("Empty", 50032, cls="Notepad"))
        assert uia.list_elements(123) == []

    def test_scan_timeout(self, monkeypatch):
        def slow(handle, limit):
            time.sleep(0.3)
            return []

        monkeypatch.setattr(uia, "_list_elements", slow)
        assert uia.list_elements(1, timeout=0.05) is None
        assert "timed out" in (uia.last_error() or "")

    def test_scan_load_failure(self, monkeypatch):
        monkeypatch.setattr(uia, "_load", lambda: (None, None, {}))
        assert uia.list_elements(1) is None
        assert "comtypes" in (uia.last_error() or "")


# ---------------------------------------------------------------------------
# desktop.get_interactive_elements
# ---------------------------------------------------------------------------


def _install_win32(monkeypatch, fg=111, children=((222, "Edit", "", (1, 2, 11, 22)),)):
    by_hwnd = {c[0]: c for c in children}
    gui = SimpleNamespace(
        GetForegroundWindow=lambda: fg,
        EnumChildWindows=lambda hwnd, cb, extra: [cb(c[0], extra) for c in children],
        IsWindowVisible=lambda h: True,
        GetClassName=lambda h: by_hwnd[h][1],
        GetWindowText=lambda h: by_hwnd[h][2],
        GetWindowRect=lambda h: by_hwnd[h][3],
    )
    monkeypatch.setattr(desktop, "win32gui", gui)
    monkeypatch.setattr(desktop, "HAS_WIN32", True)
    return gui


UIA_ITEM = {
    "name": "OK",
    "control_type": "Button",
    "localized_type": "кнопка",
    "class_name": "Button",
    "automation_id": "okBtn",
    "help_text": "Confirm",
    "rect": {"x": 100, "y": 100, "width": 80, "height": 30},
    "depth": 1,
}


class TestGetInteractiveElements:
    def test_uia_path_maps_items(self, monkeypatch):
        _install_win32(monkeypatch)
        calls = []
        monkeypatch.setattr(uia, "list_elements", lambda h, limit=50: calls.append((h, limit)) or [dict(UIA_ITEM)])
        elements = desktop.get_interactive_elements(use_uia=True, limit=50)
        assert calls == [(111, 50)]
        assert len(elements) == 1
        el = elements[0]
        assert el["index"] == 1 and el["uia"] is True
        assert el["name"] == "OK" and el["text"] == "OK" and el["class"] == "Button"
        assert el["control_type"] == "Button" and el["localized_type"] == "кнопка"
        assert el["automation_id"] == "okBtn" and el["help_text"] == "Confirm"
        assert el["rect"] == {"left": 100, "top": 100, "right": 180, "bottom": 130}
        assert "fallback_note" not in el

    def test_explicit_handle_is_used(self, monkeypatch):
        _install_win32(monkeypatch)
        calls = []
        monkeypatch.setattr(uia, "list_elements", lambda h, limit=50: calls.append(h) or [dict(UIA_ITEM)])
        desktop.get_interactive_elements(handle=222)
        assert calls == [222]

    def test_uia_failure_falls_back_to_win32(self, monkeypatch):
        _install_win32(monkeypatch)
        monkeypatch.setattr(uia, "list_elements", lambda h, limit=50: None)
        monkeypatch.setattr(uia, "last_error", lambda: "UIA element scan timed out after 5s")
        elements = desktop.get_interactive_elements(use_uia=True)
        assert len(elements) == 1
        el = elements[0]
        assert el["uia"] is False and el["class"] == "Edit" and el["text"] == ""
        assert el["rect"] == {"left": 1, "top": 2, "right": 11, "bottom": 22}
        assert el["fallback_note"] == "UIA element scan timed out after 5s"

    def test_uia_empty_falls_back_with_note(self, monkeypatch):
        _install_win32(monkeypatch)
        monkeypatch.setattr(uia, "list_elements", lambda h, limit=50: [])
        elements = desktop.get_interactive_elements(use_uia=True)
        assert elements[0]["fallback_note"] == "no UIA elements found"

    def test_uia_disabled_skips_uia(self, monkeypatch):
        _install_win32(monkeypatch)
        called = []
        monkeypatch.setattr(uia, "list_elements", lambda h, limit=50: called.append(h) or [dict(UIA_ITEM)])
        elements = desktop.get_interactive_elements(use_uia=False)
        assert called == []
        assert elements[0]["uia"] is False
        assert "fallback_note" not in elements[0]


# ---------------------------------------------------------------------------
# Snapshot tool output
# ---------------------------------------------------------------------------

UIA_ITEMS = [
    {
        "index": 1,
        "uia": True,
        "class": "Button",
        "text": "OK",
        "name": "OK",
        "control_type": "Button",
        "localized_type": "кнопка",
        "automation_id": "okBtn",
        "help_text": "Confirm",
        "rect": {"left": 100, "top": 100, "right": 180, "bottom": 130},
    },
    {
        "index": 2,
        "uia": True,
        "class": "Edit",
        "text": "",
        "name": "",
        "control_type": "Edit",
        "localized_type": "поле",
        "automation_id": "15",
        "help_text": "",
        "rect": {"left": 10, "top": 10, "right": 110, "bottom": 30},
    },
]


def _mock_snapshot_desktop(monkeypatch, elements):
    mock = MagicMock()
    mock.enumerate_windows.return_value = []
    mock.get_interactive_elements.return_value = elements
    mock._get_system_language.return_value = "en-US"
    monkeypatch.setattr(main, "desktop", mock)
    return mock


class TestSnapshotUiaOutput:
    def test_default_uia_elements_output(self, monkeypatch):
        mock = _mock_snapshot_desktop(monkeypatch, UIA_ITEMS)
        out = _text(_call_tool("Snapshot", use_vision=False))
        assert "**Interactive Elements (foreground window, UIA):**" in out
        assert "  [1] Button (кнопка) 'OK' — center (140,115) [class Button, id okBtn, tip 'Confirm']" in out
        assert "  [2] Edit (поле) — center (60,20) [class Edit, id 15]" in out
        assert "UIA fallback" not in out
        kwargs = mock.get_interactive_elements.call_args.kwargs
        assert kwargs.get("use_uia") is True and kwargs.get("limit") == 50

    def test_uia_false_uses_legacy_format(self, monkeypatch):
        legacy = [
            {
                "index": 1,
                "uia": False,
                "class": "Edit",
                "text": "hello",
                "rect": {"left": 10, "top": 20, "right": 110, "bottom": 60},
            }
        ]
        mock = _mock_snapshot_desktop(monkeypatch, legacy)
        out = _text(_call_tool("Snapshot", use_vision=False, uia=False))
        assert "**Interactive Elements (foreground window):**" in out
        assert "  [1] hello — center (60,40)" in out
        assert "UIA" not in out.split("**Interactive Elements")[1]
        assert mock.get_interactive_elements.call_args.kwargs.get("use_uia") is False

    def test_fallback_note_is_shown(self, monkeypatch):
        legacy = [
            {
                "index": 1,
                "uia": False,
                "class": "Edit",
                "text": "",
                "rect": {"left": 1, "top": 2, "right": 11, "bottom": 22},
                "fallback_note": "UIA element scan timed out after 5s",
            }
        ]
        _mock_snapshot_desktop(monkeypatch, legacy)
        out = _text(_call_tool("Snapshot", use_vision=False))
        assert "**Interactive Elements (foreground window):**" in out
        assert "  (UIA fallback: UIA element scan timed out after 5s)" in out
        assert "  [1] Edit — center (6,12)" in out

    def test_empty_uia_elements_note(self, monkeypatch):
        _mock_snapshot_desktop(monkeypatch, [])
        out = _text(_call_tool("Snapshot", use_vision=False))
        assert "**Interactive Elements (foreground window, UIA):**" in out
        assert "try uia=false" in out

    def test_empty_with_uia_false_has_no_section(self, monkeypatch):
        _mock_snapshot_desktop(monkeypatch, [])
        out = _text(_call_tool("Snapshot", use_vision=False, uia=False))
        assert "Interactive Elements" not in out
