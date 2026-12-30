"""System information for GetSystemInfo: identity, privileges, session, power, disks, locale."""

from __future__ import annotations

import ctypes
import datetime
import getpass
import locale
import os
import platform
import socket
import subprocess
from ctypes import wintypes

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


# ----------------------------------------------------------------- session ---

_WTS_STATES = {
    0: "interactive",
    1: "connected",
    2: "connect-query",
    3: "shadow",
    4: "disconnected",
    5: "idle",
    6: "listen",
    7: "reset",
    8: "down",
    9: "init",
}


def _format_session(
    session_id: int | None,
    name: str | None,
    state: str,
    lock: str | None,
) -> str:
    """Format Session line and derive the GUI flag (interactive desktop available)."""
    if state == "interactive":
        screen = lock or "unknown"
        gui = "no (screen locked)" if screen == "locked" else "yes"
    else:
        screen = "n/a"
        gui = f"no (session {state})"
    sid = "?" if session_id is None else str(session_id)
    return f"{sid} · {name or 'unknown'} · {state} · screen: {screen} · gui: {gui}"


def _windows_lock_state(wts, session_id: int) -> str | None:
    """Query WTSSessionInfoEx SessionFlags: 1 = unlocked, 0 = locked."""
    try:
        wts.WTSQuerySessionInformationW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte)),
            ctypes.POINTER(wintypes.DWORD),
        ]
        wts.WTSQuerySessionInformationW.restype = wintypes.BOOL
        wts.WTSFreeMemory.argtypes = [wintypes.LPVOID]
        wts.WTSFreeMemory.restype = None
        buf = ctypes.POINTER(ctypes.c_ubyte)()
        size = wintypes.DWORD()
        if wts.WTSQuerySessionInformationW(0, session_id, 25, ctypes.byref(buf), ctypes.byref(size)):
            try:
                raw = bytes(buf[: min(size.value, 16)])
                if len(raw) >= 12:
                    flags = int.from_bytes(raw[8:12], "little", signed=True)
                    if flags == 1:
                        return "unlocked"
                    if flags == 0:
                        return "locked"
            finally:
                wts.WTSFreeMemory(buf)
    except Exception:
        pass
    return None


def _input_desktop_lock_state() -> str | None:
    """Fallback: input desktop is 'Default' when unlocked, 'Winlogon' when locked."""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        user32.OpenInputDesktop.restype = wintypes.HANDLE
        user32.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetUserObjectInformationW.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        handle = user32.OpenInputDesktop(0, False, 0x0001)
        if not handle:
            return None
        try:
            name_buf = ctypes.create_unicode_buffer(256)
            needed = wintypes.DWORD()
            if user32.GetUserObjectInformationW(handle, 2, name_buf, ctypes.sizeof(name_buf), ctypes.byref(needed)):
                name = name_buf.value.lower()
                if name == "default":
                    return "unlocked"
                if name in ("winlogon", "screen-saver"):
                    return "locked"
        finally:
            user32.CloseDesktop(handle)
    except Exception:
        pass
    return None


def _get_session_info() -> str:
    """Current Windows session: id, name, state, screen lock, derived gui flag."""
    if not _is_windows():
        return "n/a (non-Windows)"
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
        session_id = wintypes.DWORD()
        if not kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session_id)):
            return "unknown"
        sid = int(session_id.value)

        class WTS_SESSION_INFO(ctypes.Structure):
            _fields_ = [
                ("SessionId", wintypes.DWORD),
                ("pWinStationName", wintypes.LPWSTR),
                ("State", ctypes.c_int),
            ]

        wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
        wts.WTSEnumerateSessionsW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(WTS_SESSION_INFO)),
            ctypes.POINTER(wintypes.DWORD),
        ]
        wts.WTSEnumerateSessionsW.restype = wintypes.BOOL
        wts.WTSFreeMemory.argtypes = [wintypes.LPVOID]
        wts.WTSFreeMemory.restype = None
        name: str | None = None
        state_code: int | None = None
        ptr = ctypes.POINTER(WTS_SESSION_INFO)()
        count = wintypes.DWORD()
        if wts.WTSEnumerateSessionsW(0, 0, 1, ctypes.byref(ptr), ctypes.byref(count)):
            try:
                for i in range(count.value):
                    item = ptr[i]
                    if item.SessionId == sid:
                        name = item.pWinStationName
                        state_code = item.State
                        break
            finally:
                wts.WTSFreeMemory(ptr)
        state = _WTS_STATES.get(state_code, f"state-{state_code}") if state_code is not None else "unknown"
        lock = _windows_lock_state(wts, sid)
        if lock is None and state == "interactive":
            lock = _input_desktop_lock_state()
        return _format_session(sid, name or os.environ.get("SESSIONNAME"), state, lock)
    except Exception:
        return "unknown"


# ------------------------------------------------------------------- power ---


def _format_power(
    ac: bool | None,
    percent: int | None,
    battery_present: bool | None,
    charging: bool | None,
    battery_state: str | None,
    remaining_minutes: int | None,
) -> str:
    """Format power source/battery state; AC vs battery is the primary signal."""
    if battery_present is False:
        if ac is True:
            return "AC (no battery)"
        if ac is False:
            return "battery (no battery detected)"
        return "unknown (no battery)"
    if ac is True:
        details: list[str] = []
        if percent is not None:
            details.append(f"battery {percent}%")
        if charging is True:
            details.append("charging")
        elif battery_state:
            details.append(battery_state)
        elif charging is False and percent is not None and percent >= 100:
            details.append("fully charged")
        return "AC" + (f" ({', '.join(details)})" if details else "")
    if ac is False:
        details = []
        if charging is True:
            details.append("charging")
        elif battery_state:
            details.append(battery_state)
        elif charging is False:
            details.append("discharging")
        if remaining_minutes is not None:
            details.append(f"~{remaining_minutes // 60}h {remaining_minutes % 60:02d}m left")
        head = "battery" + (f" {percent}%" if percent is not None else "")
        return head + (f" ({', '.join(details)})" if details else "")
    details = []
    if percent is not None:
        details.append(f"battery {percent}%")
    if charging is True:
        details.append("charging")
    elif charging is False:
        details.append("not charging")
    return "unknown" + (f" ({', '.join(details)})" if details else "")


def _get_power_info() -> str:
    """Power source: AC vs battery, charge percent, charging state, remaining time."""
    if not _is_windows():
        try:
            battery = psutil.sensors_battery()
        except Exception:
            battery = None
        if battery is None:
            return "unknown (no battery)"
        ac = None if battery.power_plugged is None else bool(battery.power_plugged)
        percent = None if battery.percent is None or battery.percent < 0 else int(round(battery.percent))
        charging = (ac is True and percent is not None and percent < 100) if ac is not None else None
        state = None
        if ac is False:
            state = "discharging"
        elif ac is True and percent is not None and percent >= 100:
            state = "fully charged"
        remaining = None
        if ac is False and battery.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN):
            if battery.secsleft and battery.secsleft > 0:
                remaining = max(1, int(round(battery.secsleft / 60)))
        return _format_power(ac, percent, True, charging, state, remaining)
    try:

        class SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", wintypes.BYTE),
                ("BatteryFlag", wintypes.BYTE),
                ("BatteryLifePercent", wintypes.BYTE),
                ("SystemStatusFlag", wintypes.BYTE),
                ("BatteryLifeTime", wintypes.DWORD),
                ("BatteryFullLifeTime", wintypes.DWORD),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetSystemPowerStatus.argtypes = [ctypes.POINTER(SYSTEM_POWER_STATUS)]
        kernel32.GetSystemPowerStatus.restype = wintypes.BOOL
        status = SYSTEM_POWER_STATUS()
        if not kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return "unknown"
        ac = {0: False, 1: True}.get(status.ACLineStatus)
        flag = status.BatteryFlag
        if flag == 255:
            battery_present: bool | None = None
        elif flag & 128:
            battery_present = False
        else:
            battery_present = True
        percent = None if status.BatteryLifePercent == 255 else int(status.BatteryLifePercent)
        charging = None if flag == 255 else bool(flag & 8)
        state: str | None = None
        if flag != 255:
            if flag & 4:
                state = "critical"
            elif flag & 2:
                state = "low"
            elif flag & 8:
                state = "charging"
            elif ac is True and percent is not None and percent >= 100:
                state = "fully charged"
            elif ac is False:
                state = "discharging"
        remaining = None
        if ac is False and status.BatteryLifeTime not in (0, 0xFFFFFFFF):
            remaining = max(1, int(round(status.BatteryLifeTime / 60)))
        return _format_power(ac, percent, battery_present, charging, state, remaining)
    except Exception:
        return "unknown"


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
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        primary = (int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1)))
        virtual = (int(user32.GetSystemMetrics(78)), int(user32.GetSystemMetrics(79)))
        monitors = int(user32.GetSystemMetrics(80)) or None
        dpi: int | None = None
        try:
            dpi = int(user32.GetDpiForSystem())
        except Exception:
            try:
                user32.GetDC.argtypes = [wintypes.HWND]
                user32.GetDC.restype = wintypes.HDC
                user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
                gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
                gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
                gdi32.GetDeviceCaps.restype = ctypes.c_int
                hdc = user32.GetDC(0)
                dpi = int(gdi32.GetDeviceCaps(hdc, 88))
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


# ---------------------------------------------------------- virtualization ---

_GENERIC_HW = {
    "",
    "default string",
    "system product name",
    "to be filled by o.e.m.",
    "to be filled by oem",
    "not applicable",
    "not specified",
    "none",
    "unknown",
    "system manufacturer",
    "o.e.m.",
}


def _read_reg(root, path: str, name: str) -> str | None:
    try:
        import winreg

        with winreg.OpenKey(root, path) as key:
            value, _ = winreg.QueryValueEx(key, name)
            return str(value) if value not in (None, "") else None
    except Exception:
        return None


def _get_registry_hw_info() -> dict[str, str | None]:
    try:
        import winreg
    except Exception:
        return {}
    bios = r"HARDWARE\DESCRIPTION\System\BIOS"
    sysinfo = r"SYSTEM\CurrentControlSet\Control\SystemInformation"
    return {
        "bios_mfr": _read_reg(winreg.HKEY_LOCAL_MACHINE, bios, "SystemManufacturer")
        or _read_reg(winreg.HKEY_LOCAL_MACHINE, sysinfo, "SystemManufacturer"),
        "bios_model": _read_reg(winreg.HKEY_LOCAL_MACHINE, bios, "SystemProductName")
        or _read_reg(winreg.HKEY_LOCAL_MACHINE, sysinfo, "SystemProductName"),
        "bios_vendor": _read_reg(winreg.HKEY_LOCAL_MACHINE, bios, "BIOSVendor"),
        "bios_version": _read_reg(winreg.HKEY_LOCAL_MACHINE, bios, "BIOSVersion"),
        "board_mfr": _read_reg(winreg.HKEY_LOCAL_MACHINE, bios, "BaseBoardManufacturer"),
        "board_product": _read_reg(winreg.HKEY_LOCAL_MACHINE, bios, "BaseBoardProduct"),
        "disk_enum0": _read_reg(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\Disk\Enum", "0"),
    }


def _query_wmi_computer_system() -> dict[str, object]:
    """Best-effort Win32_ComputerSystem/BIOS query via PowerShell (PS2 fallback via WMI classes)."""
    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "if (Get-Command Get-CimInstance -ErrorAction SilentlyContinue) "
        "{ $cs = Get-CimInstance Win32_ComputerSystem; $b = Get-CimInstance Win32_BIOS } "
        "else { $cs = Get-WmiObject Win32_ComputerSystem; $b = Get-WmiObject Win32_BIOS }; "
        'Write-Output ("Manufacturer=" + $cs.Manufacturer); '
        'Write-Output ("Model=" + $cs.Model); '
        'Write-Output ("HypervisorPresent=" + $cs.HypervisorPresent); '
        'Write-Output ("BIOSVendor=" + $b.Manufacturer); '
        'Write-Output ("BIOSVersion=" + $b.Version)'
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=10,
        )
        text = result.stdout.decode("utf-8", "replace") if result.stdout else ""
        data: dict[str, object] = {}
        for line in text.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                value = value.strip()
                data[key.strip()] = value or None
        if data:
            raw_hp = str(data.get("HypervisorPresent") or "").lower()
            if raw_hp in ("true", "false"):
                data["HypervisorPresent"] = raw_hp == "true"
            else:
                data["HypervisorPresent"] = None
            return data
    except Exception:
        pass
    try:
        result = subprocess.run(
            ["wmic", "computersystem", "get", "Manufacturer,Model,HypervisorPresent", "/format:csv"],
            capture_output=True,
            timeout=8,
        )
        lines = [ln for ln in result.stdout.decode("cp866", "replace").splitlines() if ln.strip()]
        if len(lines) >= 2:
            headers = [h.strip().lower() for h in lines[0].split(",")]
            values = [v.strip() for v in lines[1].split(",")]
            row = dict(zip(headers, values))
            hp = str(row.get("hypervisorpresent") or "").lower()
            return {
                "Manufacturer": row.get("manufacturer") or None,
                "Model": row.get("model") or None,
                "HypervisorPresent": (hp == "true") if hp in ("true", "false") else None,
            }
    except Exception:
        pass
    return {}


def _classify_virtualization(signals: dict[str, object]) -> tuple[bool, str | None]:
    """Return (is_guest, hypervisor_type) from DMI/BIOS/disk evidence."""
    mfr = str(signals.get("manufacturer") or "").lower()
    model = str(signals.get("model") or "").lower()
    bios_mfr = str(signals.get("bios_mfr") or "").lower()
    bios_model = str(signals.get("bios_model") or "").lower()
    bios_vendor = str(signals.get("bios_vendor") or "").lower()
    bios_version = str(signals.get("bios_version") or "").lower()
    board_mfr = str(signals.get("board_mfr") or "").lower()
    board_product = str(signals.get("board_product") or "").lower()
    disk_enum = str(signals.get("disk_enum0") or "").lower()
    hay = " ".join([mfr, model, bios_mfr, bios_model, bios_vendor, bios_version, board_mfr, board_product, disk_enum])
    if "vmware" in hay:
        return True, "VMware"
    if "virtualbox" in hay or "innotek" in hay:
        return True, "VirtualBox"
    if "parallels" in hay:
        return True, "Parallels"
    if "xen" in hay:
        return True, "Xen"
    if any(token in hay for token in ("qemu", "kvm", "proxmox", "bochs", "virtio")):
        if "proxmox" in hay:
            return True, "KVM/QEMU (Proxmox VE)"
        return True, "KVM/QEMU"
    if "hyper-v" in hay or ("microsoft" in mfr and "virtual machine" in model):
        return True, "Hyper-V"
    if "amazon" in hay or "ec2" in hay:
        return True, "AWS (KVM/Nitro)"
    if "google compute" in hay:
        return True, "Google Compute Engine (KVM)"
    if "virtual" in model or "virtual" in mfr:
        return True, "unknown hypervisor"
    return False, None


def _format_hardware_label(signals: dict[str, object]) -> str | None:
    """Human hardware label for physical hosts (board preferred, then model/manufacturer)."""
    board_mfr = str(signals.get("board_mfr") or "").strip()
    board_product = str(signals.get("board_product") or "").strip()
    mfr = str(signals.get("manufacturer") or signals.get("bios_mfr") or "").strip()
    model = str(signals.get("model") or signals.get("bios_model") or "").strip()
    if board_product.lower() not in _GENERIC_HW:
        if board_mfr.lower() not in _GENERIC_HW and board_mfr.lower() not in board_product.lower():
            return f"{board_mfr} {board_product}"
        return board_product
    if model.lower() not in _GENERIC_HW:
        if mfr.lower() not in _GENERIC_HW and mfr.lower() not in model.lower():
            return f"{mfr} {model}"
        return model
    if mfr.lower() not in _GENERIC_HW:
        return mfr
    return None


def _effective_hypervisor_present(guest: bool | None, hypervisor_present: bool | None) -> bool | None:
    """A detected guest always implies a hypervisor; WMI lacks HypervisorPresent on Win7."""
    if hypervisor_present is None and guest is True:
        return True
    return hypervisor_present


def _format_virtualization(
    guest: bool | None,
    vm_type: str | None,
    hypervisor_present: bool | None,
    hardware: str | None,
) -> str:
    hp = {True: "yes", False: "no", None: "unknown"}[hypervisor_present]
    if guest is True:
        return f"yes — {vm_type or 'unknown hypervisor'}; hypervisor present: {hp}"
    if guest is False:
        hw = f" ({hardware})" if hardware else ""
        return f"no — physical{hw}; hypervisor present: {hp}"
    return f"unknown; hypervisor present: {hp}"


def _get_virtualization_info() -> str:
    if not _is_windows():
        return "n/a (non-Windows)"
    reg = _get_registry_hw_info()
    wmi = _query_wmi_computer_system()
    signals: dict[str, object] = {
        "manufacturer": wmi.get("Manufacturer") or reg.get("bios_mfr"),
        "model": wmi.get("Model") or reg.get("bios_model"),
        "bios_mfr": reg.get("bios_mfr"),
        "bios_model": reg.get("bios_model"),
        "bios_vendor": wmi.get("BIOSVendor") or reg.get("bios_vendor"),
        "bios_version": wmi.get("BIOSVersion") or reg.get("bios_version"),
        "board_mfr": reg.get("board_mfr"),
        "board_product": reg.get("board_product"),
        "disk_enum0": reg.get("disk_enum0"),
    }
    guest, vm_type = _classify_virtualization(signals)
    hp = wmi.get("HypervisorPresent")
    if not isinstance(hp, bool):
        hp = None
    hp = _effective_hypervisor_present(guest, hp)
    return _format_virtualization(guest, vm_type, hp, _format_hardware_label(signals))


# ------------------------------------------------------------------- disks ---


def _format_size(num: float) -> str:
    """Human-readable size (1024-based units)."""
    if num < 1024:
        return f"{int(num)}B"
    value = float(num)
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        value /= 1024
        if value < 1024 or unit == "PB":
            return f"{value:.1f}{unit}"
    return f"{value:.1f}PB"


def _format_disks(entries: list[dict[str, object]]) -> str:
    """Format all logical disks, each with media type (SSD/HDD/CD-DVD/...)."""
    if not entries:
        return "**Disks:** none detected"
    lines = ["**Disks:**"]
    for e in entries:
        mount = str(e.get("mount") or "?")
        kind = str(e.get("kind") or "Unknown")
        details = [str(x) for x in (e.get("details") or []) if x]
        type_str = kind + (f" ({', '.join(details)})" if details else "")
        pct = e.get("percent")
        used = e.get("used")
        total = e.get("total")
        if pct is not None and used is not None and total is not None:
            usage = f" — {float(pct):.1f}% ({_format_size(float(used))} / {_format_size(float(total))})"
        else:
            usage = " — usage unknown"
        fs = f" [{e.get('fstype')}]" if e.get("fstype") else ""
        sep = " " if mount.endswith(":") else ": "
        lines.append(f"- {mount}{sep}{type_str}{usage}{fs}")
    return "\n".join(lines)


def _classify_disk_media(
    media: str | None,
    seek_penalty: bool | None,
    trim_enabled: bool | None,
    bus: str | None = "",
    model: str | None = "",
) -> str:
    """Return SSD/HDD when reliable, or ``likely SSD``/``likely HDD`` when inferred."""
    media_upper = (media or "").strip().upper()
    if media_upper in ("SSD", "HDD"):
        return media_upper
    if seek_penalty is True:
        return "HDD"
    if seek_penalty is False:
        return "SSD"
    bus_l = (bus or "").lower()
    model_l = (model or "").lower()
    if "nvme" in bus_l:
        return "SSD"
    if trim_enabled is True:
        return "likely SSD"
    if any(token in model_l for token in ("ssd", "nvme", "flash")):
        return "likely SSD"
    if any(token in model_l for token in ("hdd", "rotational", "hard disk")):
        return "likely HDD"
    if trim_enabled is False:
        return "likely HDD"
    if any(token in bus_l for token in ("virtio", "scsi")) or any(
        token in model_l for token in ("virtio", "qemu", "vmware", "virtual")
    ):
        return "likely SSD"
    return "likely SSD"


def _get_drive_type(mount: str) -> int | None:
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetDriveTypeW.restype = wintypes.UINT
        return int(kernel32.GetDriveTypeW(mount))
    except Exception:
        return None


def _open_volume(device: str):
    """Open \\\\.\\X: for storage queries; returns handle or None."""
    try:
        root = device.rstrip("\\")
        if len(root) == 2 and root[1] == ":":
            path = "\\\\.\\" + root
        else:
            return None
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        invalid = wintypes.HANDLE(-1).value
        handle = kernel32.CreateFileW(path, 0, 3, None, 3, 0, None)
        if not handle or handle == invalid:
            return None
        return handle
    except Exception:
        return None


def _storage_property(device: str, prop_id: int) -> bytes | None:
    """Query IOCTL_STORAGE_QUERY_PROPERTY for a volume; returns descriptor bytes or None."""
    handle = _open_volume(device)
    if handle is None:
        return None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.DeviceIoControl.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPVOID,
        ]
        kernel32.DeviceIoControl.restype = wintypes.BOOL
        query = (ctypes.c_ubyte * 12)()
        query[0:4] = prop_id.to_bytes(4, "little")
        desc = (ctypes.c_ubyte * 128)()
        returned = wintypes.DWORD(0)
        ok = kernel32.DeviceIoControl(handle, 0x002D1400, query, 12, desc, 128, ctypes.byref(returned), None)
        if ok and returned.value:
            return bytes(desc[: returned.value])
    except Exception:
        pass
    finally:
        try:
            ctypes.WinDLL("kernel32").CloseHandle(handle)
        except Exception:
            pass
    return None


def _seek_penalty(device: str) -> bool | None:
    """True = HDD (seek penalty), False = SSD, None = unsupported."""
    desc = _storage_property(device, 7)  # StorageDeviceSeekPenaltyProperty
    if desc and len(desc) >= 12:
        return bool(desc[8])
    return None


def _trim_enabled(device: str) -> bool | None:
    desc = _storage_property(device, 8)  # StorageDeviceTrimProperty
    if desc and len(desc) >= 12:
        return bool(desc[8])
    return None


def _parse_legacy_disk_lines(text: str) -> list[dict[str, object]]:
    """Parse `Win32_DiskDrive` fallback lines: ``index|interface|model|size`` (PS2.0-compatible)."""
    disks: list[dict[str, object]] = []
    for raw_line in (text or "").lstrip("\ufeff").splitlines():
        line = raw_line.strip().lstrip("\ufeff")
        parts = line.split("|")
        if len(parts) != 4:
            continue
        index, interface, model, size_text = (part.strip() for part in parts)
        if not index.isdigit():
            continue
        try:
            size = int(size_text)
        except ValueError:
            continue
        disks.append(
            {
                "DeviceID": index,
                "FriendlyName": model,
                "MediaType": "",
                "BusType": interface,
                "Size": size,
            }
        )
    return disks


def _get_physical_disks() -> tuple[dict[str, dict[str, object]], list[dict[str, object]]]:
    """Map drive letter -> physical disk and list physical disks (Windows 8+ Storage cmdlets)."""
    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "$parts = @(Get-Partition -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter } | "
        "Select-Object @{n='Letter';e={[string]$_.DriveLetter}},DiskNumber); "
        "$disks = @(Get-PhysicalDisk -ErrorAction SilentlyContinue | "
        "Select-Object DeviceID,FriendlyName,MediaType,BusType,Size); "
        "[pscustomobject]@{Partitions=$parts;Disks=$disks} | ConvertTo-Json -Depth 4 -Compress"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=15,
        )
        import json

        text = result.stdout.decode("utf-8", "replace") if result.stdout else ""
        data = json.loads(text) if text.strip() else {}
    except Exception:
        data = {}

    def _as_list(value: object) -> list[dict[str, object]]:
        if isinstance(value, dict):
            return [value]
        if isinstance(value, list):
            return [x for x in value if isinstance(x, dict)]
        return []

    raw_parts = _as_list(data.get("Partitions"))
    disks = _as_list(data.get("Disks"))
    if not disks:
        # Windows 7 / PowerShell 2.0: Storage cmdlets and ConvertTo-Json are unavailable.
        try:
            legacy_script = (
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                "Get-WmiObject Win32_DiskDrive | ForEach-Object { "
                "[string]$_.Index + '|' + [string]$_.InterfaceType + '|' + "
                "[string]$_.Model + '|' + [string]$_.Size }"
            )
            legacy = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", legacy_script],
                capture_output=True,
                timeout=15,
            )
            legacy_text = legacy.stdout.decode("utf-8-sig", "replace") if legacy.stdout else ""
            disks = _parse_legacy_disk_lines(legacy_text)
        except Exception:
            disks = []
    by_letter: dict[str, dict[str, object]] = {}
    by_number: dict[int, dict[str, object]] = {}
    for disk in disks:
        try:
            number = int(str(disk.get("DeviceID", "")).strip())
        except Exception:
            continue
        by_number[number] = disk
    for part in raw_parts:
        letter = str(part.get("Letter") or "").strip().upper()
        try:
            number = int(part.get("DiskNumber"))
        except Exception:
            continue
        disk = by_number.get(number)
        if letter and disk:
            by_letter[letter] = disk
    return by_letter, disks


def _match_physical_disk(
    by_letter: dict[str, dict[str, object]],
    disks: list[dict[str, object]],
    mount: str,
    total: int | None,
) -> dict[str, object] | None:
    letter = mount.rstrip("\\").rstrip(":").upper()
    if letter in by_letter:
        return by_letter[letter]
    if total:
        best: dict[str, object] | None = None
        best_diff = None
        for disk in disks:
            try:
                size = int(disk.get("Size") or 0)
            except Exception:
                continue
            if size <= 0 or size < total * 0.95:
                continue
            diff = abs(size - total) / max(total, 1)
            if diff <= 0.25 and (best_diff is None or diff < best_diff):
                best = disk
                best_diff = diff
        return best
    return None


def _get_disks_info() -> str:
    """All logical disks with media type (SSD/HDD/CD-DVD/...), usage and filesystem."""
    try:
        parts = psutil.disk_partitions(all=False)
    except Exception:
        parts = []
    if not _is_windows():
        entries = []
        for p in parts:
            entry: dict[str, object] = {
                "mount": p.mountpoint,
                "kind": "Disk",
                "details": [p.device] if p.device else [],
                "fstype": p.fstype,
            }
            try:
                usage = psutil.disk_usage(p.mountpoint)
                entry.update(percent=usage.percent, used=usage.used, total=usage.total)
            except Exception:
                pass
            entries.append(entry)
        return _format_disks(entries)

    by_letter, disks = _get_physical_disks()
    entries: list[dict[str, object]] = []
    for p in parts:
        text = " ".join([p.opts or "", p.fstype or ""]).lower()
        entry = {"mount": p.mountpoint.rstrip("\\") or p.mountpoint, "fstype": p.fstype}
        try:
            usage = psutil.disk_usage(p.mountpoint)
            entry.update(percent=usage.percent, used=usage.used, total=usage.total)
        except Exception:
            entry.update(percent=None, used=None, total=None)
        drive_type = _get_drive_type(p.mountpoint)
        is_cd = drive_type == 5 or "cdrom" in text or p.fstype.upper() in ("CDFS", "UDF")
        is_removable = drive_type == 2 or "removable" in text
        is_network = drive_type == 4
        is_fixed = drive_type == 3 or (drive_type is None and "fixed" in text)
        if is_cd:
            entry["kind"] = "CD/DVD"
        elif is_network:
            entry["kind"] = "Network"
        elif is_removable:
            entry["kind"] = "Removable"
        elif is_fixed:
            physical = _match_physical_disk(by_letter, disks, p.mountpoint, entry.get("total"))  # type: ignore[arg-type]
            details: list[str] = []
            if physical:
                bus = str(physical.get("BusType") or "").strip()
                model = str(physical.get("FriendlyName") or "").strip()
                if bus:
                    details.append(bus)
                if model:
                    details.append(model)
            media = str(physical.get("MediaType") or "").strip() if physical else ""
            bus = str(physical.get("BusType") or "").strip() if physical else ""
            model = str(physical.get("FriendlyName") or "").strip() if physical else ""
            penalty = _seek_penalty(p.device)
            trim = _trim_enabled(p.device)
            kind = _classify_disk_media(media, penalty, trim, bus, model)
            if trim is True and kind.startswith("likely"):
                details.append("TRIM")
            entry["kind"] = kind
            entry["details"] = details
        else:
            entry["kind"] = "Unknown"
        entries.append(entry)
    return _format_disks(entries)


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
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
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
    """Return system info: host/user/privileges/session/screen/power/virtualization/disks/locale + resources."""
    cpu_pct = psutil.cpu_percent(interval=0.5)
    cpu_count = psutil.cpu_count()
    mem = psutil.virtual_memory()
    boot = datetime.datetime.fromtimestamp(psutil.boot_time())
    now = datetime.datetime.now()
    uptime = now - boot
    net = psutil.net_io_counters()
    return "\n".join(
        [
            f"**System:** {platform.system()} {platform.release()} ({platform.machine()})",
            f"**Host:** {_get_host_info()}",
            f"**User:** {_get_user_info()}",
            f"**Privileges:** {_get_privileges()}",
            f"**Session:** {_get_session_info()}",
            f"**Screen:** {_get_screen_info()}",
            f"**Power:** {_get_power_info()}",
            f"**Virtualization:** {_get_virtualization_info()}",
            f"**Locale:** {_get_locale_info()}",
            f"**CPU:** {cpu_pct}% ({cpu_count} cores)",
            f"**Memory:** {mem.percent}% — {mem.used // 1048576}MB / {mem.total // 1048576}MB",
            _get_disks_info(),
            f"**Network:** Sent {net.bytes_sent // 1048576}MB / Recv {net.bytes_recv // 1048576}MB",
            f"**Uptime:** {str(uptime).split('.')[0]} (boot: {boot.strftime('%Y-%m-%d %H:%M')})",
        ]
    )
