"""Screen recording — capture frames and produce an animated GIF."""

from __future__ import annotations

import base64
import ctypes
import io
import os
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageGrab

MIN_DURATION = 0.1
MAX_DURATION = 10.0
MIN_FPS = 1
MAX_FPS = 15


def _cursor_pos() -> tuple[int, int] | None:
    """Current mouse cursor position in screen coordinates (Windows only; None elsewhere)."""
    try:
        from ctypes import wintypes

        class POINT(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        user32.GetCursorPos.restype = ctypes.c_bool
        point = POINT()
        if user32.GetCursorPos(ctypes.byref(point)):
            return int(point.x), int(point.y)
    except Exception:
        pass
    return None


def _draw_cursor(img: Image.Image, x: int, y: int) -> None:
    """Draw a white arrow cursor with a black outline at (x, y) on *img* in place."""
    draw = ImageDraw.Draw(img)
    shape = [(0, 0), (0, 17), (4, 13), (8, 20), (11, 19), (7, 12), (12, 12)]
    points = [(x + dx, y + dy) for dx, dy in shape]
    draw.polygon(points, fill=(255, 255, 255))
    draw.line(points + [points[0]], fill=(0, 0, 0), width=1)


def _save_gif(data: bytes, save_path: str) -> dict | None:
    """Save GIF bytes to *save_path* (directory/trailing slash -> timestamped .gif)."""
    raw = (save_path or "").strip()
    if not raw:
        return None
    raw = os.path.expandvars(os.path.expanduser(raw))
    path = Path(raw)
    if raw.endswith(("/", "\\")) or (path.exists() and path.is_dir()):
        path = path / f"screenrecord-{time.strftime('%Y%m%d-%H%M%S')}.gif"
    elif path.suffix.lower() != ".gif":
        path = path.with_suffix(".gif")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"path": str(path), "bytes": len(data), "format": "GIF"}


def format_summary(meta: dict) -> str:
    """Human-readable summary of a recording (returned next to the GIF image)."""
    native = meta.get("native") or {}
    image = meta.get("image") or {}
    cursor = "yes" if meta.get("cursor") else "no"
    frames = int(meta.get("frames") or 0)
    gif_frames = int(meta.get("gif_frames") or frames)
    if gif_frames != frames:
        frame_text = f"{frames} captured → {gif_frames} GIF frame" + ("s" if gif_frames != 1 else "")
    else:
        frame_text = f"{frames} frame" + ("s" if frames != 1 else "")
    duration = float(meta.get("duration") or 0)
    requested = meta.get("requested_duration")
    duration_text = f"{duration:.2f}s"
    if requested is not None and abs(float(requested) - duration) >= 0.05:
        duration_text += f" (requested {float(requested):.2f}s)"
    lines = [
        f"Recorded {duration_text} at {meta.get('fps')}fps — {frame_text}, GIF {meta.get('gif_bytes', 0) / 1024:.1f}KB",
        f"target: {meta.get('target')}; native {native.get('width')}x{native.get('height')} → "
        f"{image.get('width')}x{image.get('height')} (scale {meta.get('scale', 1):.3f}); cursor: {cursor}",
    ]
    saved = meta.get("saved")
    if saved:
        lines.append(f"Saved: {saved['path']} ({saved['bytes']} bytes)")
    return "\n".join(lines)


def record_screen(
    duration: float = 3.0,
    fps: int = 5,
    *,
    bbox: tuple[int, int, int, int] | None = None,
    target: str = "full desktop",
    max_width: int = 800,
    cursor: bool = True,
    save_path: str = "",
) -> tuple[str, dict]:
    """Record a screen rectangle for *duration* seconds at *fps* and return (base64 GIF, metadata).

    Args:
        duration: Recording length in seconds, clamped to 0.1–10.0.
        fps: Frames per second, clamped to 1–15.
        bbox: Screen rectangle (left, top, right, bottom) to capture; None = full desktop.
        target: Human label for the captured area (full desktop / monitor N / window ... / region ...).
        max_width: Downscale frames wider than this; 0 = native resolution (no resize).
        cursor: Draw the mouse cursor arrow into every frame when its position is available.
        save_path: Optional path on the host to save the GIF (dir/trailing slash -> timestamped file).
    """
    duration = min(max(float(duration), MIN_DURATION), MAX_DURATION)
    fps = min(max(int(fps), MIN_FPS), MAX_FPS)
    max_width = max(0, int(max_width))
    total_frames = max(1, int(round(duration * fps)))
    interval = 1.0 / fps

    raw_frames: list[Image.Image] = []
    start = time.monotonic()
    for index in range(total_frames):
        target_time = start + index * interval
        now = time.monotonic()
        if now < target_time:
            time.sleep(target_time - now)
        raw_frames.append(ImageGrab.grab(bbox=bbox, all_screens=True))
    elapsed = time.monotonic() - start

    native_w, native_h = raw_frames[0].size
    scale = 1.0
    out_w, out_h = native_w, native_h
    if max_width > 0 and native_w > max_width:
        scale = max_width / native_w
        out_w = max_width
        out_h = max(1, int(round(native_h * scale)))
    origin_x = bbox[0] if bbox else 0
    origin_y = bbox[1] if bbox else 0

    frames: list[Image.Image] = []
    cursor_frames = 0
    for raw in raw_frames:
        img = raw
        if (out_w, out_h) != (native_w, native_h):
            img = img.resize((out_w, out_h), Image.Resampling.LANCZOS)
        if cursor:
            pos = _cursor_pos()
            if pos is not None:
                cx = int(round((pos[0] - origin_x) * scale))
                cy = int(round((pos[1] - origin_y) * scale))
                if 0 <= cx < img.width and 0 <= cy < img.height:
                    _draw_cursor(img, cx, cy)
                    cursor_frames += 1
        frames.append(img)

    buf = io.BytesIO()
    frame_duration_ms = max(20, int(round(1000 / fps)))
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=frame_duration_ms,
        loop=0,
        optimize=True,
    )
    gif_bytes = buf.getvalue()
    try:
        gif_frames = int(getattr(Image.open(io.BytesIO(gif_bytes)), "n_frames", 1))
    except Exception:
        gif_frames = len(frames)
    saved = _save_gif(gif_bytes, save_path)
    meta = {
        "target": target,
        "region": {"x": origin_x, "y": origin_y, "width": native_w, "height": native_h},
        "native": {"width": native_w, "height": native_h},
        "image": {"width": out_w, "height": out_h},
        "scale": round(scale, 4),
        "duration": round(total_frames / fps, 2),
        "requested_duration": round(duration, 2),
        "elapsed": round(elapsed, 2),
        "fps": fps,
        "frames": len(frames),
        "gif_frames": gif_frames,
        "cursor": bool(cursor),
        "cursor_frames": cursor_frames,
        "gif_bytes": len(gif_bytes),
        "saved": saved,
    }
    return base64.b64encode(gif_bytes).decode(), meta
