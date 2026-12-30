"""Tests for GetSystemInfo host/user/privileges/screen/locale fields."""

from __future__ import annotations

from winremote import sysinfo


class TestPrivilegesFormat:
    def test_elevated_administrator(self):
        assert (
            sysinfo._format_privileges(True, True, "High", is_windows=True)
            == "administrator — elevated, admin group: yes, integrity: High"
        )

    def test_uac_limited_administrator(self):
        assert (
            sysinfo._format_privileges(False, True, "Medium", is_windows=True)
            == "administrator (UAC-limited) — not elevated, admin group: yes, integrity: Medium"
        )

    def test_standard_user(self):
        assert (
            sysinfo._format_privileges(False, False, "Medium", is_windows=True)
            == "standard user — not elevated, admin group: no, integrity: Medium"
        )

    def test_unknown_parts(self):
        out = sysinfo._format_privileges(None, None, None, is_windows=True)
        assert "elevation unknown" in out and "admin group: unknown" in out

    def test_posix(self):
        assert sysinfo._format_privileges(True, None, None, is_windows=False) == "root (elevated)"
        assert sysinfo._format_privileges(False, None, None, is_windows=False) == "non-root"

    def test_integrity_from_groups(self):
        text = (
            '"BUILTIN\\Администраторы","Alias","S-1-5-32-544","Mandatory group"\n'
            '"Обязательная метка\\Высокий обязательный уровень","Label","S-1-16-12288",""\n'
        )
        assert sysinfo._integrity_from_groups(text) == "High"
        assert sysinfo._integrity_from_groups('"x","Label","S-1-16-8192",""') == "Medium"
        assert sysinfo._integrity_from_groups("") is None


class TestScreenFormat:
    def test_single_monitor(self):
        assert sysinfo._format_screen((1280, 800), (1280, 800), 1, 96) == "1280x800 (primary), 1 monitor, DPI 96 (100%)"

    def test_multi_monitor_virtual_desktop(self):
        assert (
            sysinfo._format_screen((1920, 1080), (3840, 1080), 2, 120)
            == "1920x1080 (primary), virtual 3840x1080 across 2 monitors, DPI 120 (125%)"
        )

    def test_unknown(self):
        assert sysinfo._format_screen(None, None, None, None) == "unknown"


class TestLocaleFormat:
    def test_windows_style(self):
        out = sysinfo._format_locale("ru_RU", "ru_RU", "ru_RU", 1251, 866, 65001, "utf-8", "UTC+03:00 (RTZ 2)")
        assert out == (
            "UI ru_RU, system ru_RU, regional ru_RU; ANSI 1251 / OEM 866 / console 65001; "
            "Python utf-8; TZ UTC+03:00 (RTZ 2)"
        )

    def test_locale_name_mapping(self):
        table = {0x419: "ru_RU", 0x409: "en_US"}
        assert sysinfo._locale_name(0x419, table) == "ru_RU"
        assert sysinfo._locale_name(0x409, table) == "en_US"
        assert sysinfo._locale_name(0x999, table) == "0x0999"
        assert sysinfo._locale_name(None, table) is None

    def test_user_format(self):
        assert sysinfo._format_user("MCP-W10X64", "mark") == "MCP-W10X64\\mark"
        assert sysinfo._format_user("", "mark") == "mark"
        assert sysinfo._format_user(None, "mark") == "mark"


class TestSystemInfoOutput:
    def test_identity_fields_present(self):
        out = sysinfo.get_system_info()
        for prefix in (
            "**System:**",
            "**Host:**",
            "**User:**",
            "**Privileges:**",
            "**Screen:**",
            "**Locale:**",
            "**CPU:**",
            "**Memory:**",
            "**Disk",
            "**Network:**",
            "**Uptime:**",
        ):
            assert prefix in out, f"missing {prefix!r} in:\n{out}"
        lines = out.splitlines()
        assert len(lines) == 11
        # Host/User/Privileges/Screen/Locale come before resource stats.
        idx = {line.split(":**")[0]: i for i, line in enumerate(lines)}
        for key in ("**Host", "**User", "**Privileges", "**Screen", "**Locale"):
            assert idx[key] < idx["**CPU"]
