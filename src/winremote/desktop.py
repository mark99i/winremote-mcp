"""Win32 desktop interactions — screenshots, window enumeration, UI elements."""

from __future__ import annotations

import base64
import ctypes
import io
import locale
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

try:
    import pyautogui

    PYAUTOGUI_IMPORT_ERROR: Exception | None = None
except Exception as e:  # pragma: no cover - environment-specific import failure
    pyautogui = None
    PYAUTOGUI_IMPORT_ERROR = e

# Win32 imports (will fail on non-Windows — caught at tool level)
try:
    import win32api  # noqa: F401
    import win32clipboard
    import win32con
    import win32gui
    import win32process

    HAS_WIN32 = True
except ImportError:
    HAS_WIN32 = False

from PIL import Image, ImageDraw, ImageFont, ImageGrab

from winremote import uia

# Enable DPI awareness so screenshots capture native resolution (e.g. 4K)
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _require_pyautogui() -> None:
    if pyautogui is None:
        detail = f" ({PYAUTOGUI_IMPORT_ERROR})" if PYAUTOGUI_IMPORT_ERROR else ""
        raise RuntimeError("pyautogui is unavailable; desktop control requires an interactive GUI session" + detail)


def _tobool(v: bool | str) -> bool:
    """Handle MCP's bool-as-string quirk."""
    if isinstance(v, bool):
        return v
    return str(v).lower() in ("true", "1", "yes")


def _get_system_language() -> str:
    """Return current Windows display language."""
    try:
        return locale.getdefaultlocale()[0] or "en_US"
    except Exception:
        return "en_US"


# ---------------------------------------------------------------------------
# Keyboard input and shortcuts (layout-independent via SendInput)
# ---------------------------------------------------------------------------

_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004

_VK_TAB = 0x09
_VK_RETURN = 0x0D
_VK_CONTROL = 0x11
_VK_DELETE = 0x2E
_VK_A = 0x41

_TEXT_SPECIAL_VKS = {"\n": _VK_RETURN, "\r": _VK_RETURN, "\t": _VK_TAB}


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


def _get_user32() -> object:
    """Return the Win32 user32 DLL, or None when running outside Windows."""
    win_dll = getattr(ctypes, "WinDLL", None)
    if win_dll is None:
        return None
    try:
        return win_dll("user32", use_last_error=True)
    except OSError:
        return None


_USER32 = _get_user32()


def _key_event(vk: int = 0, scan: int = 0, flags: int = 0) -> _INPUT:
    event = _INPUT()
    event.type = _INPUT_KEYBOARD
    event.u.ki.wVk = vk
    event.u.ki.wScan = scan
    event.u.ki.dwFlags = flags
    event.u.ki.time = 0
    event.u.ki.dwExtraInfo = None
    return event


def _vk_events(vk: int) -> list[_INPUT]:
    return [_key_event(vk=vk), _key_event(vk=vk, flags=_KEYEVENTF_KEYUP)]


def _send_inputs(events: list[_INPUT]) -> None:
    """Send keyboard events through SendInput, raising if any were dropped."""
    if _USER32 is None:
        raise RuntimeError("SendInput is only available on Windows")
    array = (_INPUT * len(events))(*events)
    sent = _USER32.SendInput(len(events), array, ctypes.sizeof(_INPUT))
    if sent != len(events):
        raise OSError(f"SendInput sent {sent}/{len(events)} events (winerror {ctypes.get_last_error()})")


def _char_events(char: str) -> list[_INPUT]:
    """Translate one character into SendInput keyboard events.

    Special keys are sent as virtual keys; every other character goes out as
    UTF-16 code units with KEYEVENTF_UNICODE, which bypasses the active
    keyboard layout and IME composition. Astral characters become a surrogate
    pair of code units.
    """
    vk = _TEXT_SPECIAL_VKS.get(char)
    if vk is not None:
        return _vk_events(vk)
    events: list[_INPUT] = []
    data = char.encode("utf-16-le", "surrogatepass")
    for offset in range(0, len(data), 2):
        code_unit = int.from_bytes(data[offset : offset + 2], "little")
        events.append(_key_event(scan=code_unit, flags=_KEYEVENTF_UNICODE))
        events.append(_key_event(scan=code_unit, flags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP))
    return events


def type_text(text: str, clear: bool = False, press_enter: bool = False, interval: float = 0.04) -> int:
    """Type *text* into the focused window and return the number of characters.

    On Windows the text is sent as Unicode key events (SendInput with
    KEYEVENTF_UNICODE), so it is independent of the active keyboard layout:
    Cyrillic, Latin and other characters arrive as-is regardless of layout or
    IME state. A 40 ms gap between characters is used because faster bursts
    (e.g. 2 ms) can corrupt digits in the Windows 11 Notepad input queue.
    Outside Windows (e.g. unit tests) pyautogui is used as a best-effort
    fallback.

    Args:
        text: Text to type.
        clear: Select all (Ctrl+A) and delete existing content first.
        press_enter: Press Enter after typing.
        interval: Delay between characters in seconds.
    """
    if _USER32 is not None:
        if clear:
            _send_inputs(
                [
                    _key_event(vk=_VK_CONTROL),
                    _key_event(vk=_VK_A),
                    _key_event(vk=_VK_A, flags=_KEYEVENTF_KEYUP),
                    _key_event(vk=_VK_CONTROL, flags=_KEYEVENTF_KEYUP),
                    *_vk_events(_VK_DELETE),
                ]
            )
            time.sleep(0.05)
        for char in text:
            _send_inputs(_char_events(char))
            if interval:
                time.sleep(interval)
        if press_enter:
            _send_inputs(_vk_events(_VK_RETURN))
        return len(text)

    # Fallback outside Windows: best-effort pyautogui.
    if clear:
        pyautogui.hotkey("ctrl", "a")
        pyautogui.press("delete")
        time.sleep(0.05)
    pyautogui.typewrite(text, interval=0.02) if text.isascii() else pyautogui.write(text)
    if press_enter:
        pyautogui.press("enter")
    return len(text)


# Shortcut tokens: named keys, single Latin letters/digits, US-layout punctuation.
_VK_MENU = 0x12
_VK_SHIFT = 0x10
_VK_LWIN = 0x5B
_VK_RWIN = 0x5C

_VK_NAMES = {
    "ctrl": _VK_CONTROL,
    "control": _VK_CONTROL,
    "alt": _VK_MENU,
    "shift": _VK_SHIFT,
    "win": _VK_LWIN,
    "winleft": _VK_LWIN,
    "winright": _VK_RWIN,
    "enter": _VK_RETURN,
    "return": _VK_RETURN,
    "tab": _VK_TAB,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "bs": 0x08,
    "delete": _VK_DELETE,
    "del": _VK_DELETE,
    "insert": 0x2D,
    "ins": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "capslock": 0x14,
    "printscreen": 0x2C,
    "prtsc": 0x2C,
    "pause": 0x13,
    "apps": 0x5D,
    "menu": 0x5D,
}
_VK_NAMES.update({f"f{i}": 0x6F + i for i in range(1, 25)})

# OEM keys (US layout positions) for single-character shortcuts such as "ctrl+/".
_VK_PUNCTUATION = {
    "-": 0xBD,
    "=": 0xBB,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    "[": 0xDB,
    "]": 0xDD,
    "`": 0xC0,
}


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


def _get_user32() -> object:
    """Return the Win32 user32 DLL, or None when running outside Windows."""
    win_dll = getattr(ctypes, "WinDLL", None)
    if win_dll is None:
        return None
    try:
        return win_dll("user32", use_last_error=True)
    except OSError:
        return None


_USER32 = _get_user32()


def _key_event(vk: int = 0, scan: int = 0, flags: int = 0) -> _INPUT:
    event = _INPUT()
    event.type = _INPUT_KEYBOARD
    event.u.ki.wVk = vk
    event.u.ki.wScan = scan
    event.u.ki.dwFlags = flags
    event.u.ki.time = 0
    event.u.ki.dwExtraInfo = None
    return event


def _send_inputs(events: list[_INPUT]) -> None:
    """Send keyboard events through SendInput, raising if any were dropped."""
    if _USER32 is None:
        raise RuntimeError("SendInput is only available on Windows")
    array = (_INPUT * len(events))(*events)
    sent = _USER32.SendInput(len(events), array, ctypes.sizeof(_INPUT))
    if sent != len(events):
        raise OSError(f"SendInput sent {sent}/{len(events)} events (winerror {ctypes.get_last_error()})")


def _shortcut_vk(token: str) -> int:
    """Map one shortcut token (``ctrl``, ``a``, ``f4``) to a virtual-key code."""
    name = token.strip().lower()
    if name in _VK_NAMES:
        return _VK_NAMES[name]
    if len(name) == 1:
        if name.isascii() and name.isalpha():
            return ord(name.upper())
        if name.isdigit():
            return ord(name)
        if name in _VK_PUNCTUATION:
            return _VK_PUNCTUATION[name]
    raise ValueError(f"unknown key name: {token!r}")


def hotkey(keys: str) -> list[str]:
    """Execute a keyboard shortcut such as ``ctrl+c``, ``alt+tab`` or ``win+r``.

    On Windows the combination is sent through SendInput using virtual-key
    codes, so Latin-letter shortcuts work on any keyboard layout. pyautogui's
    ``hotkey`` maps printable characters with ``VkKeyScanA`` at import time,
    which yields an invalid code for Latin letters while a non-Latin layout
    (e.g. Russian) is active, so ``ctrl+a``/``ctrl+v``/``win+r`` silently do
    nothing. Outside Windows (e.g. unit tests) pyautogui remains the fallback.

    Args:
        keys: Shortcut string with tokens separated by ``+``.

    Returns:
        The parsed key tokens (lowercased).
    """
    parts = [part.strip().lower() for part in keys.split("+")]
    if not parts or any(not part for part in parts):
        raise ValueError(f"invalid shortcut: {keys!r}")
    vks = [_shortcut_vk(part) for part in parts]

    if _USER32 is not None:
        events = [_key_event(vk=vk) for vk in vks]
        events += [_key_event(vk=vk, flags=_KEYEVENTF_KEYUP) for vk in reversed(vks)]
        _send_inputs(events)
        return parts

    # Fallback outside Windows: best-effort pyautogui.
    pyautogui.hotkey(*parts)
    return parts


# ---------------------------------------------------------------------------
# Window info
# ---------------------------------------------------------------------------


@dataclass
class WindowInfo:
    handle: int
    title: str
    rect: tuple[int, int, int, int]  # left, top, right, bottom
    visible: bool
    pid: int = 0

    @property
    def width(self) -> int:
        return self.rect[2] - self.rect[0]

    @property
    def height(self) -> int:
        return self.rect[3] - self.rect[1]


def enumerate_windows() -> list[WindowInfo]:
    """List all visible top-level windows."""
    if not HAS_WIN32:
        raise RuntimeError("pywin32 not installed — run `pip install pywin32`")
    results: list[WindowInfo] = []

    def _cb(hwnd: int, _extra: None) -> bool:
        if not win32gui.IsWindowVisible(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd)
        if not title:
            return True
        rect = win32gui.GetWindowRect(hwnd)
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            pid = 0
        results.append(WindowInfo(handle=hwnd, title=title, rect=rect, visible=True, pid=pid))
        return True

    win32gui.EnumWindows(_cb, None)
    return results


def get_interactive_elements(use_uia: bool = True, limit: int = 50, handle: int = 0) -> list[dict]:
    """List interactive elements of a window (foreground window by default).

    With ``use_uia=True`` (default) elements come from UI Automation's Control
    View; if UIA is unavailable, fails, or finds nothing, the legacy Win32
    child-window enumeration is used as a fallback.
    """
    if not HAS_WIN32:
        raise RuntimeError("pywin32 not installed — run `pip install pywin32`")
    fg = int(handle or 0) or win32gui.GetForegroundWindow()
    if not fg:
        return []
    fallback_note = None
    if use_uia:
        try:
            from winremote import uia

            found = uia.list_elements(fg, limit=limit)
            if found:
                return [
                    {
                        "index": i,
                        "uia": True,
                        "class": it["class_name"],
                        "text": it["name"],
                        "name": it["name"],
                        "control_type": it["control_type"],
                        "localized_type": it["localized_type"],
                        "automation_id": it["automation_id"],
                        "help_text": it["help_text"],
                        "rect": {
                            "left": it["rect"]["x"],
                            "top": it["rect"]["y"],
                            "right": it["rect"]["x"] + it["rect"]["width"],
                            "bottom": it["rect"]["y"] + it["rect"]["height"],
                        },
                    }
                    for i, it in enumerate(found, 1)
                ]
            fallback_note = "no UIA elements found" if found == [] else (uia.last_error() or "UIA unavailable")
        except Exception as exc:
            fallback_note = f"{type(exc).__name__}: {exc}"
    elements: list[dict] = []
    idx = [0]

    def _cb(hwnd: int, _extra: None) -> bool:
        if not win32gui.IsWindowVisible(hwnd):
            return True
        cls = win32gui.GetClassName(hwnd)
        text = win32gui.GetWindowText(hwnd)
        try:
            rect = win32gui.GetWindowRect(hwnd)
        except Exception:
            return True
        idx[0] += 1
        element = {
            "index": idx[0],
            "uia": False,
            "class": cls,
            "text": text,
            "rect": {"left": rect[0], "top": rect[1], "right": rect[2], "bottom": rect[3]},
        }
        if fallback_note:
            element["fallback_note"] = fallback_note
        elements.append(element)
        return True

    try:
        win32gui.EnumChildWindows(fg, _cb, None)
    except Exception:
        pass
    return elements


# ---------------------------------------------------------------------------
# Screenshot
# ---------------------------------------------------------------------------


def _get_monitor_bbox(monitor: int) -> tuple[int, int, int, int] | None:
    """Get bounding box for a specific monitor (1-indexed). Returns None for all monitors."""
    if monitor <= 0:
        return None  # all monitors
    try:
        if HAS_WIN32:
            monitors = win32api.EnumDisplayMonitors()
            if monitor <= len(monitors):
                _hmon, _hdc, rect = monitors[monitor - 1]
                return (rect[0], rect[1], rect[2], rect[3])
            raise IndexError(f"Monitor {monitor} not found (have {len(monitors)})")
        else:
            raise RuntimeError("pywin32 needed for specific monitor selection")
    except Exception:
        raise


def take_screenshot(quality: int = 75, max_width: int = 0, monitor: int = 0) -> str:
    """Capture screen, return base64 JPEG. Resizes if wider than max_width.

    Args:
        quality: JPEG quality 1-100.
        max_width: Max width in pixels. 0=no resize (native resolution).
        monitor: 0=all monitors, 1/2/3=specific monitor.
    """
    if monitor == 0:
        img = ImageGrab.grab(all_screens=True)
    else:
        bbox = _get_monitor_bbox(monitor)
        img = ImageGrab.grab(bbox=bbox)
    # Resize if needed
    if max_width > 0 and img.width > max_width:
        ratio = max_width / img.width
        new_height = int(img.height * ratio)
        img = img.resize((max_width, new_height), resample=3)  # LANCZOS
    # Convert to JPEG
    if img.mode in ("RGBA", "LA"):
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


# ---------------------------------------------------------------------------
# Snapshot: window/region capture, coordinate grid, save to file
# ---------------------------------------------------------------------------

_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79


def _virtual_screen_rect() -> tuple[int, int, int, int]:
    """Return (left, top, right, bottom) of the virtual desktop in screen coordinates."""
    if HAS_WIN32:
        try:
            x = win32api.GetSystemMetrics(_SM_XVIRTUALSCREEN)
            y = win32api.GetSystemMetrics(_SM_YVIRTUALSCREEN)
            w = win32api.GetSystemMetrics(_SM_CXVIRTUALSCREEN)
            h = win32api.GetSystemMetrics(_SM_CYVIRTUALSCREEN)
            if w > 0 and h > 0:
                return (x, y, x + w, y + h)
        except Exception:
            pass
    try:
        img = ImageGrab.grab(all_screens=True)
        return (0, 0, img.width, img.height)
    except Exception:
        return (0, 0, 0, 0)


def _resolve_capture_rect(
    window: int,
    region: tuple[int, int, int, int] | None,
    monitor: int,
) -> tuple[tuple[int, int, int, int], str]:
    """Resolve which screen rectangle to capture and return (bbox, target label)."""
    screen = _virtual_screen_rect()
    if screen[2] <= screen[0] or screen[3] <= screen[1]:
        raise RuntimeError("Could not determine the screen bounds")
    if window and region is not None:
        raise ValueError("specify either 'window' or 'region', not both")
    if window:
        if not HAS_WIN32:
            raise RuntimeError("pywin32 not installed — window capture requires it")
        hwnd = int(window)
        if not win32gui.IsWindow(hwnd):
            raise ValueError(f"window handle {hwnd} not found")
        title = win32gui.GetWindowText(hwnd)
        wl, wt, wr, wb = win32gui.GetWindowRect(hwnd)
        left = max(wl, screen[0])
        top = max(wt, screen[1])
        right = min(wr, screen[2])
        bottom = min(wb, screen[3])
        if right <= left or bottom <= top:
            raise ValueError(
                f"window [{hwnd}] '{title}' is minimized or outside the screen "
                f"(rect {wl},{wt},{wr},{wb}; screen {screen[0]},{screen[1]}-{screen[2]},{screen[3]})"
            )
        return (left, top, right, bottom), f"window [{hwnd}] '{title}'"
    if region is not None:
        x, y, w, h = region
        if w <= 0 or h <= 0:
            raise ValueError(f"region {x},{y},{w},{h} has non-positive size")
        left = max(x, screen[0])
        top = max(y, screen[1])
        right = min(x + w, screen[2])
        bottom = min(y + h, screen[3])
        if right <= left or bottom <= top:
            raise ValueError(
                f"region {x},{y},{w},{h} is outside the screen {screen[0]},{screen[1]}-{screen[2]},{screen[3]}"
            )
        return (left, top, right, bottom), f"region x={left} y={top} w={right - left} h={bottom - top}"
    if monitor and monitor > 0:
        bbox = _get_monitor_bbox(monitor)
        left = max(bbox[0], screen[0])
        top = max(bbox[1], screen[1])
        right = min(bbox[2], screen[2])
        bottom = min(bbox[3], screen[3])
        if right <= left or bottom <= top:
            raise ValueError(f"monitor {monitor} is outside the virtual screen")
        return (left, top, right, bottom), f"monitor {monitor}"
    return screen, "full desktop"


def _draw_grid(img: Image.Image, origin_x: int, origin_y: int, scale: float, step: int) -> None:
    """Draw a coordinate grid over *img* in place.

    Lines sit at multiples of *step* in screen coordinates and their labels
    show screen coordinates, so they stay meaningful when the image is
    downscaled by *scale*.
    """
    if step <= 0:
        step = 100
    width, height = img.size
    x_end = origin_x + int(round(width / scale))
    y_end = origin_y + int(round(height / scale))
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    line_color = (0, 160, 255, 110)
    label_bg = (0, 0, 0, 170)
    label_fg = (255, 255, 255, 240)
    try:
        font = ImageFont.truetype("arial.ttf", 12)
    except Exception:
        font = ImageFont.load_default()

    # Label every k-th line so labels stay readable after downscaling.
    label_every = max(1, int(math.ceil(36.0 / max(step * scale, 1e-6))))

    xs = range(math.ceil(origin_x / step) * step, x_end + 1, step)
    for index, sx in enumerate(xs):
        px = int(round((sx - origin_x) * scale))
        if not 0 <= px < width:
            continue
        draw.line([(px, 0), (px, height)], fill=line_color, width=1)
        if index % label_every == 0:
            text = str(sx)
            tw = draw.textlength(text, font=font)
            tx = px + 2 if px + tw + 8 < width else max(0, px - tw - 4)
            draw.rectangle([tx - 2, 2, tx + tw + 2, 16], fill=label_bg)
            draw.text((tx, 3), text, fill=label_fg, font=font)

    ys = range(math.ceil(origin_y / step) * step, y_end + 1, step)
    for index, sy in enumerate(ys):
        py = int(round((sy - origin_y) * scale))
        if not 0 <= py < height:
            continue
        draw.line([(0, py), (width, py)], fill=line_color, width=1)
        if index % label_every == 0:
            text = str(sy)
            tw = draw.textlength(text, font=font)
            draw.rectangle([2, py + 1, tw + 8, py + 17], fill=label_bg)
            draw.text((5, py + 2), text, fill=label_fg, font=font)

    img.paste(overlay, (0, 0), overlay)


def _save_snapshot(img: Image.Image, save_path: str, quality: int) -> dict:
    """Save *img* to *save_path* and return metadata about the written file."""
    raw = os.path.expanduser(save_path.strip())
    if not raw:
        raise ValueError("save_path is empty")
    path = Path(raw)
    if raw.endswith(("/", "\\")) or (path.exists() and path.is_dir()):
        path = path / f"snapshot-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
    fmt = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}.get(path.suffix.lower())
    if fmt is None:
        path = path.with_suffix(".jpg")
        fmt = "JPEG"
    if not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "PNG":
        img.save(path, format="PNG")
    else:
        img.save(path, format="JPEG", quality=quality, optimize=True)
    return {"path": str(path), "bytes": path.stat().st_size, "format": fmt}


def capture_snapshot(
    quality: int = 75,
    max_width: int = 0,
    monitor: int = 0,
    window: int = 0,
    region: tuple[int, int, int, int] | None = None,
    grid: bool = False,
    grid_step: int = 100,
    save_path: str = "",
) -> tuple[str, dict]:
    """Capture the desktop (or a window/region/monitor), optionally add a grid and save it.

    Returns ``(base64 JPEG, metadata)``. Metadata reports the captured screen
    rectangle, native and output image sizes, the downscale factor and the
    saved file (when ``save_path`` is given), so callers can map image
    coordinates back to screen coordinates honestly.
    """
    bbox, target = _resolve_capture_rect(window, region, monitor)
    img = ImageGrab.grab(bbox=bbox, all_screens=True)
    if img.mode in ("RGBA", "LA"):
        img = img.convert("RGB")
    origin_x, origin_y = bbox[0], bbox[1]
    native_w, native_h = img.size
    scale = 1.0
    if max_width > 0 and img.width > max_width:
        scale = max_width / img.width
        img = img.resize((max_width, int(round(img.height * scale))), Image.Resampling.LANCZOS)
    step = grid_step if grid_step > 0 else 100
    if grid:
        _draw_grid(img, origin_x, origin_y, scale, step)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    meta = {
        "target": target,
        "region": {"x": origin_x, "y": origin_y, "width": native_w, "height": native_h},
        "native": {"width": native_w, "height": native_h},
        "image": {"width": img.width, "height": img.height},
        "scale": scale,
        "grid": bool(grid),
        "grid_step": step if grid else 0,
        "saved": None,
    }
    if save_path:
        meta["saved"] = _save_snapshot(img, save_path, quality)
    return base64.b64encode(buf.getvalue()).decode(), meta


# ---------------------------------------------------------------------------
# Window management
# ---------------------------------------------------------------------------


def _is_foreground(hwnd: int) -> bool:
    """Return True if *hwnd* currently owns the foreground."""
    try:
        return int(win32gui.GetForegroundWindow()) == int(hwnd)
    except Exception:
        return False


def _bring_to_foreground(hwnd: int) -> str:
    """Bring *hwnd* to the foreground, working around the Windows foreground lock.

    ``SetForegroundWindow`` called from a background process is restricted:
    while the user has recently interacted with another window the call fails
    and only the taskbar button flashes. Try the standard fallbacks in order:

    1. a plain ``SetForegroundWindow``;
    2. a synthetic ALT key press, which releases the foreground lock;
    3. attaching the input queues of the foreground and target threads, then
       ``BringWindowToTop`` + ``SetForegroundWindow``;
    4. toggling the topmost flag so the window is visually above its
       neighbours even when keyboard focus cannot be moved.

    Returns ``"foreground"`` when *hwnd* became the foreground window,
    ``"topmost"`` when only the visual fallback was applied, and ``"none"``
    when all attempts failed.
    """
    # 1) Plain call — succeeds when the foreground lock is not held.
    try:
        win32gui.SetForegroundWindow(hwnd)
        if _is_foreground(hwnd):
            return "foreground"
    except Exception:
        pass

    # 2) Synthetic ALT press: the system treats this process as the last
    #    input receiver and releases the foreground lock.
    try:
        user32 = ctypes.windll.user32
        user32.keybd_event(win32con.VK_MENU, 0, 0, 0)
        user32.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        win32gui.SetForegroundWindow(hwnd)
        if _is_foreground(hwnd):
            return "foreground"
    except Exception:
        pass

    # 3) Attach the input queues of the current, foreground and target
    #    threads, then set the foreground window and detach again.
    try:
        user32 = ctypes.windll.user32
        current_thread = ctypes.windll.kernel32.GetCurrentThreadId()
        fg_hwnd = win32gui.GetForegroundWindow()
        target_thread = win32process.GetWindowThreadProcessId(hwnd)[0]
        fg_thread = win32process.GetWindowThreadProcessId(fg_hwnd)[0] if fg_hwnd else 0
        attached = []
        for thread_id in {fg_thread, target_thread}:
            if thread_id and thread_id != current_thread and user32.AttachThreadInput(current_thread, thread_id, True):
                attached.append(thread_id)
        try:
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        finally:
            for thread_id in attached:
                user32.AttachThreadInput(current_thread, thread_id, False)
        if _is_foreground(hwnd):
            return "foreground"
    except Exception:
        pass

    # 4) Last resort: toggle topmost so the window is above its neighbours
    #    even if keyboard focus could not be moved.
    try:
        flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
        win32gui.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)
        return "topmost"
    except Exception:
        return "none"


def find_window(title: str) -> int:
    """Return the best fuzzy-matched visible window handle for a title, or 0."""
    if not HAS_WIN32 or not title:
        return 0
    from thefuzz import fuzz

    best_score = 0
    hwnd = 0
    for w in enumerate_windows():
        score = fuzz.partial_ratio(title.lower(), w.title.lower())
        if score > best_score:
            best_score = score
            hwnd = w.handle
    return hwnd if best_score >= 50 else 0


def window_state(handle: int) -> dict:
    """Describe a window: title, class, pid, rect and state flags."""
    if not HAS_WIN32:
        return {"handle": int(handle), "error": "pywin32 not installed — run `pip install pywin32`"}
    try:
        rect = win32gui.GetWindowRect(handle)
        _, pid = win32process.GetWindowThreadProcessId(handle)
        try:
            placement = win32gui.GetWindowPlacement(handle)
        except Exception:
            placement = None
        state = {
            "handle": int(handle),
            "title": win32gui.GetWindowText(handle),
            "class": win32gui.GetClassName(handle),
            "pid": int(pid or 0),
            "rect": {
                "x": int(rect[0]),
                "y": int(rect[1]),
                "width": int(rect[2] - rect[0]),
                "height": int(rect[3] - rect[1]),
            },
            "minimized": bool(win32gui.IsIconic(handle)),
            "maximized": bool(placement and int(placement[1]) == win32con.SW_SHOWMAXIMIZED),
            "visible": bool(win32gui.IsWindowVisible(handle)),
            "foreground": bool(win32gui.GetForegroundWindow() == handle),
        }
        if placement and (state["minimized"] or state["maximized"]):
            try:
                normal = placement[4]
                state["normal_rect"] = {
                    "x": int(normal[0]),
                    "y": int(normal[1]),
                    "width": int(normal[2] - normal[0]),
                    "height": int(normal[3] - normal[1]),
                }
            except Exception:
                pass
        return state
    except Exception as e:
        return {"handle": int(handle), "error": str(e)}


def focus_window(title: Optional[str] = None, handle: Optional[int] = None) -> str:
    """Bring a window to the foreground. Fuzzy-match title if provided."""
    if not HAS_WIN32:
        return "Error: pywin32 not installed — run `pip install pywin32`"

    hwnd = None
    if handle:
        hwnd = handle
    elif title:
        from thefuzz import fuzz

        best_score = 0
        for w in enumerate_windows():
            score = fuzz.partial_ratio(title.lower(), w.title.lower())
            if score > best_score:
                best_score = score
                hwnd = w.handle
        if best_score < 50:
            return f"No window matching '{title}' (best score {best_score})"

    if not hwnd:
        return "No window found"

    try:
        # Restore if minimized
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)

        outcome = _bring_to_foreground(hwnd)
        window_title = win32gui.GetWindowText(hwnd)
        if outcome == "foreground":
            return f"Focused window handle={hwnd} title='{window_title}'"

        foreground = win32gui.GetForegroundWindow()
        try:
            foreground_title = win32gui.GetWindowText(foreground)
        except Exception:
            foreground_title = "?"
        if outcome == "topmost":
            return (
                f"Raised window handle={hwnd} title='{window_title}' above other windows, but it did not become "
                f"the foreground window (foreground is handle={foreground} title='{foreground_title}')"
            )
        return (
            f"Failed to bring window handle={hwnd} title='{window_title}' to the foreground "
            f"(foreground is handle={foreground} title='{foreground_title}'); "
            "the window may be on another virtual desktop or covered by an always-on-top window"
        )
    except Exception as e:
        return f"Failed to focus: {e}"


def minimize_all() -> str:
    """Win+D — show desktop."""
    try:
        _require_pyautogui()
        pyautogui.hotkey("win", "d")
        return "Minimized all windows"
    except Exception as e:
        return f"Failed: {e}"


_LAUNCH_WINDOW_TIMEOUT = 8.0


def launch_app(name: str, args: str = "", wait: float = _LAUNCH_WINDOW_TIMEOUT) -> dict:
    """Launch an app via PowerShell Start-Process and wait for its window.

    Returns a dict: name, pid, handle, state (window_state() or None), error.
    """
    import subprocess

    result: dict = {"name": name, "pid": 0, "handle": 0, "state": None, "error": None}
    before = {w.handle for w in enumerate_windows()} if HAS_WIN32 else set()
    try:
        safe_name = name.replace("'", "''")
        cmd = f"$p = Start-Process '{safe_name}'"
        if args:
            safe_args = args.replace("'", "''")
            cmd += f" -ArgumentList '{safe_args}'"
        cmd += " -PassThru; $p.Id"
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], timeout=15, capture_output=True)
        stdout = proc.stdout.decode("utf-8", "replace") if isinstance(proc.stdout, bytes) else str(proc.stdout or "")
        stderr = proc.stderr.decode("utf-8", "replace") if isinstance(proc.stderr, bytes) else str(proc.stderr or "")
        if proc.returncode != 0:
            result["error"] = stderr.strip() or f"Start-Process exit code {proc.returncode}"
            return result
        lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
        if lines:
            try:
                result["pid"] = int(lines[-1])
            except ValueError:
                pass
    except Exception as e:
        result["error"] = str(e)
        return result
    if not HAS_WIN32:
        result["error"] = "pywin32 not installed — cannot inspect windows"
        return result
    deadline = time.monotonic() + max(0.0, float(wait))
    while True:
        windows = enumerate_windows()
        handle = 0
        if result["pid"]:
            for w in windows:
                if w.pid == result["pid"]:
                    handle = w.handle
                    break
        if not handle:
            for w in windows:
                if w.handle not in before:
                    handle = w.handle
                    break
        if handle:
            result["handle"] = handle
            result["state"] = window_state(handle)
            return result
        if time.monotonic() >= deadline:
            break
        time.sleep(0.2)
    result["error"] = f"no window appeared within {wait:g}s"
    return result


def resize_window(handle: int, width: int, height: int) -> dict:
    """Resize a window by handle and return its new state."""
    if not HAS_WIN32:
        return {"handle": int(handle), "error": "pywin32 not installed — run `pip install pywin32`"}
    rect = win32gui.GetWindowRect(handle)
    win32gui.MoveWindow(handle, rect[0], rect[1], int(width), int(height), True)
    time.sleep(0.1)
    return window_state(handle)


def maximize_window(handle: int) -> dict:
    """Maximize a window by handle and return its new state."""
    if not HAS_WIN32:
        return {"handle": int(handle), "error": "pywin32 not installed — run `pip install pywin32`"}
    win32gui.ShowWindow(handle, win32con.SW_MAXIMIZE)
    time.sleep(0.2)
    return window_state(handle)


def minimize_window(handle: int) -> dict:
    """Minimize a window by handle and return its new state."""
    if not HAS_WIN32:
        return {"handle": int(handle), "error": "pywin32 not installed — run `pip install pywin32`"}
    win32gui.ShowWindow(handle, win32con.SW_MINIMIZE)
    time.sleep(0.2)
    return window_state(handle)


def close_window(handle: int, wait: float = 1.0) -> dict:
    """Send WM_CLOSE to a window and briefly wait for it to close."""
    if not HAS_WIN32:
        return {
            "handle": int(handle),
            "title": "",
            "pid": 0,
            "closed": False,
            "state": {"handle": int(handle), "error": "pywin32 not installed — run `pip install pywin32`"},
        }
    before = window_state(handle)
    if before.get("error"):
        return {"handle": int(handle), "title": "", "pid": 0, "closed": False, "state": before}
    try:
        win32gui.PostMessage(handle, win32con.WM_CLOSE, 0, 0)
    except Exception as e:
        before = dict(before)
        before["error"] = str(e)
        return {
            "handle": int(handle),
            "title": before.get("title", ""),
            "pid": before.get("pid", 0),
            "closed": False,
            "state": before,
        }
    deadline = time.monotonic() + max(0.0, float(wait))
    while time.monotonic() < deadline:
        if not win32gui.IsWindow(handle):
            break
        time.sleep(0.1)
    closed = not bool(win32gui.IsWindow(handle))
    return {
        "handle": int(handle),
        "title": before.get("title", ""),
        "pid": before.get("pid", 0),
        "closed": closed,
        "state": before if closed else window_state(handle),
    }


# ---------------------------------------------------------------------------
# Clipboard
# ---------------------------------------------------------------------------


def get_clipboard() -> str:
    if not HAS_WIN32:
        return "Error: pywin32 not installed — run `pip install pywin32`"
    try:
        win32clipboard.OpenClipboard()
        data = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        win32clipboard.CloseClipboard()
        return data
    except Exception as e:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass
        return f"Error: {e}"


def set_clipboard(text: str) -> str:
    if not HAS_WIN32:
        return "Error: pywin32 not installed — run `pip install pywin32`"
    try:
        win32clipboard.OpenClipboard()
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
        win32clipboard.CloseClipboard()
        return "Clipboard set"
    except Exception as e:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass
        return f"Error: {e}"


# ---------------------------------------------------------------------------
# Lock screen
# ---------------------------------------------------------------------------


def lock_screen() -> str:
    try:
        ctypes.windll.user32.LockWorkStation()
        return "Screen locked"
    except Exception as e:
        return f"Failed: {e}"


# ---------------------------------------------------------------------------
# Toast notification
# ---------------------------------------------------------------------------


def show_notification(title: str, message: str) -> str:
    """Show a Windows toast notification via PowerShell."""
    import subprocess
    from xml.sax.saxutils import escape as xml_escape

    safe_title = xml_escape(title)
    safe_message = xml_escape(message)

    ps = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$template = @"
<toast>
  <visual><binding template="ToastGeneric">
    <text>{safe_title}</text>
    <text>{safe_message}</text>
  </binding></visual>
</toast>
"@
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($template)
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("winremote-mcp").Show($toast)
"""
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=10, capture_output=True)
        return "Notification shown"
    except Exception as e:
        return f"Failed: {e}"


# ---------------------------------------------------------------------------
# UI element hit-test (UI Automation with Win32 fallback)
# ---------------------------------------------------------------------------


def _rect_dict(rect: object) -> dict | None:
    """Convert a Win32 (left, top, right, bottom) rectangle to the dict form."""
    try:
        left, top, right, bottom = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
    except Exception:
        return None
    return {"x": left, "y": top, "width": max(0, right - left), "height": max(0, bottom - top)}


def _win32_window_info(hwnd: int) -> dict:
    """Best-effort Win32 description of a window handle."""
    info = {"hwnd": int(hwnd), "class_name": "", "name": "", "rect": None, "process_id": 0}
    try:
        info["class_name"] = str(win32gui.GetClassName(hwnd))
    except Exception:
        pass
    try:
        info["name"] = str(win32gui.GetWindowText(hwnd))
    except Exception:
        pass
    try:
        info["rect"] = _rect_dict(win32gui.GetWindowRect(hwnd))
    except Exception:
        pass
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        info["process_id"] = int(pid or 0)
    except Exception:
        pass
    return info


def _win32_element_at(x: int, y: int) -> dict:
    """Win32 fallback for hit_test(): describe the window/control under a point."""
    info = {
        "source": "win32",
        "name": "",
        "control_type": "",
        "control_type_id": 0,
        "localized_type": "",
        "class_name": "",
        "automation_id": "",
        "help_text": "",
        "accelerator_key": "",
        "enabled": None,
        "offscreen": False,
        "process_id": 0,
        "hwnd": 0,
        "rect": None,
        "window": None,
        "ancestors": [],
        "note": None,
    }
    if not HAS_WIN32:
        return info
    try:
        hwnd = int(win32gui.WindowFromPoint((int(x), int(y))))
    except Exception:
        return info
    if not hwnd:
        return info
    own = _win32_window_info(hwnd)
    info["hwnd"] = own["hwnd"]
    info["class_name"] = own["class_name"]
    info["name"] = own["name"]
    info["rect"] = own["rect"]
    info["process_id"] = own["process_id"]
    try:
        info["enabled"] = bool(win32gui.IsWindowEnabled(hwnd))
    except Exception:
        pass
    current = hwnd
    for _ in range(8):
        try:
            parent = int(win32gui.GetParent(current))
        except Exception:
            break
        if not parent or parent == current:
            break
        info["ancestors"].append(_win32_window_info(parent))
        current = parent
    top = info["ancestors"][-1] if info["ancestors"] else own
    info["window"] = {"hwnd": top["hwnd"], "title": top["name"], "class_name": top["class_name"]}
    return info


def _fill_window_from_hwnd(info: dict) -> dict:
    """Resolve the owning top-level window via Win32 when UIA had no Window ancestor."""
    if info.get("window") is not None or not HAS_WIN32 or not info.get("hwnd"):
        return info
    hwnd = int(info["hwnd"])
    try:
        root = int(win32gui.GetAncestor(hwnd, 2))  # GA_ROOT
    except Exception:
        root = 0
    if root and root != hwnd:
        win = _win32_window_info(root)
        if win["name"] or win["class_name"]:
            info["window"] = {"hwnd": win["hwnd"], "title": win["name"], "class_name": win["class_name"]}
    return info


def hit_test(x: int, y: int, timeout: float = 5.0) -> dict:
    """Describe the UI element at screen point (x, y).

    Tries UI Automation first (``winremote.uia``; bounded by *timeout* so a hung
    application cannot block the caller), then falls back to a plain Win32
    window hit-test. ``source`` in the result is ``"uia"``, ``"win32"`` or
    ``"none"``; when UIA was skipped, ``note`` carries the reason.
    """
    note = None
    info = None
    try:
        info = uia.hit_test(int(x), int(y), timeout=timeout)
    except Exception as exc:
        note = f"{type(exc).__name__}: {exc}"
    else:
        if info is None:
            note = uia.last_error() or "UIA unavailable"
    if info is not None:
        info.setdefault("source", "uia")
        info.setdefault("note", None)
        return _fill_window_from_hwnd(info)
    fallback = _win32_element_at(x, y)
    fallback["note"] = note
    return fallback
