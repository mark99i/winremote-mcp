"""System information for GetSystemInfo: identity, privileges, screen, locale + resources."""

from __future__ import annotations

import ctypes
import datetime
import getpass
import locale
import os
import platform
import socket
import subprocess

import psutil


def _is_windows() -> bool:
    return platform.system() == "Windows"


# ---------------------------------------------------------------- identity ---


def _format_user(domain: str | None, user: str) -> str:
    domain = (domain or "").strip()
    user = (user or "").strip() or "unknown"
    if domain and domain.lower() != user.lower():
        return f"{domain}\\{user}"
    return user


def _get_host_info() -> str:
    node = (platform.node() or os.environ.get("COMPUTERNAME") or "").strip() or "unknown"
    try:
        fqdn = socket.getfqdn().strip()
    except Exception:
        fqdn = ""
    if fqdn and fqdn.lower() not in (node.lower(), "localhost", "localhost.localdomain"):
        return f"{node} ({fqdn})"
    return node


def _get_user_info() -> str:
    if _is_windows():
        domain = os.environ.get("USERDOMAIN") or ""
        user = os.environ.get("USERNAME") or ""
        if not user:
            try:
                user = getpass.getuser()
            except Exception:
                user = "unknown"
        return _format_user(domain, user)
    try:
        return getpass.getuser() or os.environ.get("USER") or "unknown"
    except Exception:
        return os.environ.get("USER") or "unknown"


# -------------------------------------------------------------- privileges ---

_INTEGRITY_SIDS = (
    ("S-1-16-16384", "System"),
    ("S-1-16-12288", "High"),
    ("S-1-16-8192", "Medium"),
    ("S-1-16-4096", "Low"),
)


def _integrity_from_groups(groups_text: str) -> str | None:
    """Derive Windows integrity level from `whoami /groups` output."""
    for sid, label in _INTEGRITY_SIDS:
        if sid in groups_text:
            return label
    return None


def _format_privileges(
    elevated: bool | None,
    admin_group: bool | None,
    integrity: str | None,
    *,
    is_windows: bool = True,
) -> str:
    if not is_windows:
        if elevated is True:
            return "root (elevated)"
        if elevated is False:
            return "non-root"
        return "unknown"
    if elevated is True and admin_group is True:
        role = "administrator"
    elif elevated is False and admin_group is True:
        role = "administrator (UAC-limited)"
    elif admin_group is False:
        role = "standard user"
    elif admin_group is True:
        role = "administrator"
    else:
        role = "user"
    details = []
    if elevated is True:
        details.append("elevated")
    elif elevated is False:
        details.append("not elevated")
    else:
        details.append("elevation unknown")
    if admin_group is True:
        details.append("admin group: yes")
    elif admin_group is False:
        details.append("admin group: no")
    else:
        details.append("admin group: unknown")
    if integrity:
        details.append(f"integrity: {integrity}")
    return f"{role} — " + ", ".join(details)


def _get_privileges() -> str:
    if not _is_windows():
        euid = os.geteuid() if hasattr(os, "geteuid") else None
        return _format_privileges(euid == 0 if euid is not None else None, None, None, is_windows=False)
    elevated: bool | None = None
    admin_group: bool | None = None
    integrity: str | None = None
    try:
        elevated = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        elevated = None
    try:
        result = subprocess.run(
            ["whoami", "/groups", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            text = result.stdout or ""
            admin_group = "S-1-5-32-544" in text
            integrity = _integrity_from_groups(text)
    except Exception:
        pass
    return _format_privileges(elevated, admin_group, integrity, is_windows=True)


# ------------------------------------------------------------------ screen ---


def _format_screen(
    primary: tuple[int, int] | None,
    virtual: tuple[int, int] | None,
    monitors: int | None,
    dpi: int | None,
) -> str:
    if not primary or primary[0] <= 0 or primary[1] <= 0:
        return "unknown"
    parts = [f"{primary[0]}x{primary[1]} (primary)"]
    if monitors and monitors > 1:
        if virtual:
            parts.append(f"virtual {virtual[0]}x{virtual[1]} across {monitors} monitors")
        else:
            parts.append(f"{monitors} monitors")
    else:
        if virtual and virtual != primary:
            parts.append(f"virtual {virtual[0]}x{virtual[1]}")
        if monitors:
            parts.append(f"{monitors} monitor" + ("s" if monitors != 1 else ""))
    if dpi and dpi > 0:
        parts.append(f"DPI {dpi} ({round(dpi / 96 * 100)}%)")
    return ", ".join(parts)


def _get_screen_info() -> str:
    if not _is_windows():
        return "n/a (non-Windows)"
    try:
        user32 = ctypes.windll.user32
        primary = (int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1)))
        virtual = (int(user32.GetSystemMetrics(78)), int(user32.GetSystemMetrics(79)))
        monitors = int(user32.GetSystemMetrics(80)) or None
        dpi: int | None = None
        try:
            dpi = int(user32.GetDpiForSystem())
        except Exception:
            try:
                hdc = user32.GetDC(0)
                dpi = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))
                user32.ReleaseDC(0, hdc)
            except Exception:
                dpi = None
        return _format_screen(
            primary if primary[0] > 0 and primary[1] > 0 else None,
            virtual if virtual[0] > 0 and virtual[1] > 0 else None,
            monitors,
            dpi if dpi and dpi > 0 else None,
        )
    except Exception:
        return "unknown"


# ------------------------------------------------------------------ locale ---


def _locale_name(lcid: int | None, table: dict | None = None) -> str | None:
    if not lcid:
        return None
    mapping = table if table is not None else getattr(locale, "windows_locale", {})
    name = mapping.get(lcid) if isinstance(mapping, dict) else None
    return str(name) if name else f"0x{lcid:04X}"


def _timezone_label() -> str | None:
    try:
        now = datetime.datetime.now().astimezone()
        offset = now.utcoffset()
        total = int(offset.total_seconds()) if offset is not None else 0
        sign = "+" if total >= 0 else "-"
        minutes = abs(total) // 60
        label = f"UTC{sign}{minutes // 60:02d}:{minutes % 60:02d}"
        name = now.tzname()
        if name and name not in ("UTC", "GMT") and not name.startswith("UTC"):
            label += f" ({name})"
        return label
    except Exception:
        return None


def _format_locale(
    ui: str | None,
    system: str | None,
    regional: str | None,
    ansi: int | None,
    oem: int | None,
    console: int | None,
    python_encoding: str | None,
    timezone_label: str | None,
) -> str:
    parts = []
    loc_bits = []
    if ui:
        loc_bits.append(f"UI {ui}")
    if system:
        loc_bits.append(f"system {system}")
    if regional:
        loc_bits.append(f"regional {regional}")
    if loc_bits:
        parts.append(", ".join(loc_bits))
    cps = []
    if ansi:
        cps.append(f"ANSI {ansi}")
    if oem:
        cps.append(f"OEM {oem}")
    if console:
        cps.append(f"console {console}")
    if cps:
        parts.append(" / ".join(cps))
    if python_encoding:
        parts.append(f"Python {python_encoding}")
    if timezone_label:
        parts.append(f"TZ {timezone_label}")
    return "; ".join(parts) if parts else "unknown"


def _get_locale_info() -> str:
    tz = _timezone_label()
    if _is_windows():
        ui = system = regional = None
        ansi = oem = console = None
        py_enc: str | None = None
        try:
            kernel32 = ctypes.windll.kernel32
            table = getattr(locale, "windows_locale", {})
            ui = _locale_name(int(kernel32.GetUserDefaultUILanguage()), table)
            system = _locale_name(int(kernel32.GetSystemDefaultUILanguage()), table)
            regional = _locale_name(int(kernel32.GetUserDefaultLCID()), table)
            ansi = int(kernel32.GetACP())
            oem = int(kernel32.GetOEMCP())
            console = int(kernel32.GetConsoleOutputCP()) or None
        except Exception:
            pass
        try:
            py_enc = locale.getencoding()
        except Exception:
            try:
                py_enc = locale.getpreferredencoding(False)
            except Exception:
                py_enc = None
        return _format_locale(ui, system, regional, ansi, oem, console, py_enc, tz)
    lang: str | None = None
    enc: str | None = None
    try:
        loc = locale.getlocale()
        lang = loc[0] or None
        enc = loc[1] or None
    except Exception:
        pass
    if not enc:
        try:
            enc = locale.getencoding()
        except Exception:
            enc = None
    return _format_locale(lang, lang, None, None, None, None, enc, tz)


# ------------------------------------------------------------------ public ---


def get_system_info() -> str:
    """Return system info: host/user/privileges/screen/locale + CPU, memory, disk, network, uptime."""
    cpu_pct = psutil.cpu_percent(interval=0.5)
    cpu_count = psutil.cpu_count()
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\") if _is_windows() else psutil.disk_usage("/")
    boot = datetime.datetime.fromtimestamp(psutil.boot_time())
    now = datetime.datetime.now()
    uptime = now - boot
    net = psutil.net_io_counters()
    disk_label = "C:" if _is_windows() else "/"
    return "\n".join(
        [
            f"**System:** {platform.system()} {platform.release()} ({platform.machine()})",
            f"**Host:** {_get_host_info()}",
            f"**User:** {_get_user_info()}",
            f"**Privileges:** {_get_privileges()}",
            f"**Screen:** {_get_screen_info()}",
            f"**Locale:** {_get_locale_info()}",
            f"**CPU:** {cpu_pct}% ({cpu_count} cores)",
            f"**Memory:** {mem.percent}% — {mem.used // 1048576}MB / {mem.total // 1048576}MB",
            f"**Disk ({disk_label}):** {disk.percent}% — {disk.used // (1024**3)}GB / {disk.total // (1024**3)}GB",
            f"**Network:** Sent {net.bytes_sent // 1048576}MB / Recv {net.bytes_recv // 1048576}MB",
            f"**Uptime:** {str(uptime).split('.')[0]} (boot: {boot.strftime('%Y-%m-%d %H:%M')})",
        ]
    )
