"""Tests for GetSystemInfo identity/session/power/disks/virtualization/locale fields."""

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


class TestSessionFormat:
    def test_interactive_unlocked(self):
        out = sysinfo._format_session(1, "Console", "interactive", "unlocked")
        assert out == "1 · Console · interactive · screen: unlocked · gui: yes"

    def test_interactive_locked(self):
        out = sysinfo._format_session(1, "Console", "interactive", "locked")
        assert out == "1 · Console · interactive · screen: locked · gui: no (screen locked)"

    def test_interactive_unknown_lock(self):
        out = sysinfo._format_session(1, "Console", "interactive", None)
        assert "screen: unknown" in out and out.endswith("gui: yes")

    def test_disconnected(self):
        out = sysinfo._format_session(2, "RDP-Tcp#72", "disconnected", None)
        assert out == "2 · RDP-Tcp#72 · disconnected · screen: n/a · gui: no (session disconnected)"


class TestPowerFormat:
    def test_ac_no_battery(self):
        assert sysinfo._format_power(True, None, False, None, None, None) == "AC (no battery)"

    def test_ac_battery_charging(self):
        out = sysinfo._format_power(True, 80, True, True, "charging", None)
        assert out == "AC (battery 80%, charging)"

    def test_ac_battery_full(self):
        out = sysinfo._format_power(True, 100, True, False, "fully charged", None)
        assert out == "AC (battery 100%, fully charged)"

    def test_on_battery_discharging(self):
        out = sysinfo._format_power(False, 43, True, False, "discharging", 80)
        assert out == "battery 43% (discharging, ~1h 20m left)"

    def test_on_battery_critical(self):
        out = sysinfo._format_power(False, 5, True, False, "critical", None)
        assert out == "battery 5% (critical)"

    def test_unknown_no_battery(self):
        assert sysinfo._format_power(None, None, False, None, None, None) == "unknown (no battery)"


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


class TestDisks:
    def test_classify_reliable(self):
        assert sysinfo._classify_disk_media("SSD", None, None) == "SSD"
        assert sysinfo._classify_disk_media("HDD", None, None) == "HDD"
        assert sysinfo._classify_disk_media("", True, None) == "HDD"
        assert sysinfo._classify_disk_media("", False, None) == "SSD"
        assert sysinfo._classify_disk_media("", None, None, bus="NVMe") == "SSD"

    def test_classify_likely(self):
        # VirtIO/QEMU disk: no seek penalty, TRIM supported -> likely SSD
        assert sysinfo._classify_disk_media("", None, True, "SCSI", "Red Hat VirtIO") == "likely SSD"
        # No TRIM support on SATA -> likely HDD
        assert sysinfo._classify_disk_media("", None, False, "SATA", "WDC WD6400") == "likely HDD"
        # Model hints
        assert sysinfo._classify_disk_media("", None, None, "SATA", "Samsung SSD 980") == "likely SSD"
        assert sysinfo._classify_disk_media("", None, None, "SATA", "ST2000DM008 HDD") == "likely HDD"
        # Never returns Unknown for fixed disks
        assert sysinfo._classify_disk_media("", None, None, "SATA", "Generic Disk") == "likely SSD"

    def test_format_size(self):
        assert sysinfo._format_size(512) == "512B"
        assert sysinfo._format_size(1024) == "1.0KB"
        assert sysinfo._format_size(63.2 * 1024**3) == "63.2GB"
        assert sysinfo._format_size(4.8 * 1024**3) == "4.8GB"

    def test_format_disks(self):
        out = sysinfo._format_disks(
            [
                {
                    "mount": "C:",
                    "kind": "likely SSD",
                    "details": ["SCSI", "Red Hat VirtIO", "TRIM"],
                    "percent": 65.5,
                    "used": 41.4 * 1024**3,
                    "total": 63.2 * 1024**3,
                    "fstype": "NTFS",
                },
                {
                    "mount": "D:",
                    "kind": "HDD",
                    "details": ["SATA", "WDC WD6400"],
                    "percent": 96.5,
                    "used": 575.3 * 1024**3,
                    "total": 596.2 * 1024**3,
                    "fstype": "NTFS",
                },
                {
                    "mount": "E:",
                    "kind": "CD/DVD",
                    "percent": 100.0,
                    "used": 0,
                    "total": 0.8 * 1024**3,
                    "fstype": "CDFS",
                },
            ]
        )
        assert out.startswith("**Disks:**\n")
        assert "- C: likely SSD (SCSI, Red Hat VirtIO, TRIM) — 65.5% (41.4GB / 63.2GB) [NTFS]" in out
        assert "- D: HDD (SATA, WDC WD6400) — 96.5% (575.3GB / 596.2GB) [NTFS]" in out
        assert "- E: CD/DVD — 100.0% (0B / 819.2MB) [CDFS]" in out

    def test_format_disks_empty(self):
        assert sysinfo._format_disks([]) == "**Disks:** none detected"


class TestVirtualization:
    def test_classify_vm_types(self):
        assert sysinfo._classify_virtualization(
            {"manufacturer": "VMware, Inc.", "model": "VMware Virtual Platform"}
        ) == (
            True,
            "VMware",
        )
        assert sysinfo._classify_virtualization({"manufacturer": "innotek GmbH", "model": "VirtualBox"}) == (
            True,
            "VirtualBox",
        )
        assert sysinfo._classify_virtualization({"manufacturer": "Xen", "model": "HVM domU"}) == (True, "Xen")
        assert sysinfo._classify_virtualization(
            {
                "manufacturer": "QEMU",
                "model": "Standard PC (Q35 + ICH9, 2009)",
                "bios_vendor": "Proxmox distribution of EDK II",
                "bios_version": "BOCHS - 1",
                "disk_enum0": "SCSI\\Disk&Ven_Red_Hat&Prod_VirtIO",
            }
        ) == (True, "KVM/QEMU (Proxmox VE)")
        assert sysinfo._classify_virtualization(
            {"manufacturer": "Microsoft Corporation", "model": "Virtual Machine"}
        ) == (True, "Hyper-V")

    def test_classify_physical_with_hypervisor_host(self):
        # work-pc: physical ASUS board with Hyper-V/WSL enabled -> HypervisorPresent=true, not a guest
        assert sysinfo._classify_virtualization(
            {
                "manufacturer": "ASUS",
                "model": "System Product Name",
                "bios_vendor": "American Megatrends Inc.",
                "bios_version": "ALASKA - 1072009",
                "board_mfr": "ASUSTeK COMPUTER INC.",
                "board_product": "PRIME B650M-A",
                "disk_enum0": "SCSI\\Disk&Ven_WDC&Prod_WD6400AARS-003BB",
            }
        ) == (False, None)
        assert sysinfo._classify_virtualization(
            {"manufacturer": "Default string", "model": "Default string", "bios_vendor": "American Megatrends"}
        ) == (False, None)

    def test_hardware_label(self):
        assert (
            sysinfo._format_hardware_label(
                {"board_mfr": "ASUSTeK COMPUTER INC.", "board_product": "PRIME B650M-A", "manufacturer": "ASUS"}
            )
            == "ASUSTeK COMPUTER INC. PRIME B650M-A"
        )
        assert sysinfo._format_hardware_label({"manufacturer": "Default string", "model": "Default string"}) is None

    def test_format_virtualization(self):
        assert (
            sysinfo._format_virtualization(True, "KVM/QEMU (Proxmox VE)", True, None)
            == "yes — KVM/QEMU (Proxmox VE); hypervisor present: yes"
        )
        assert (
            sysinfo._format_virtualization(False, None, True, "ASUSTeK COMPUTER INC. PRIME B650M-A")
            == "no — physical (ASUSTeK COMPUTER INC. PRIME B650M-A); hypervisor present: yes"
        )
        assert sysinfo._format_virtualization(False, None, False, None) == "no — physical; hypervisor present: no"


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
            "**Session:**",
            "**Screen:**",
            "**Power:**",
            "**Virtualization:**",
            "**Locale:**",
            "**CPU:**",
            "**Memory:**",
            "**Disks:**",
            "**Network:**",
            "**Uptime:**",
        ):
            assert prefix in out, f"missing {prefix!r} in:\n{out}"
        lines = out.splitlines()
        idx = {line.split(":**")[0]: i for i, line in enumerate(lines) if "**" in line}
        for key in (
            "**Host",
            "**User",
            "**Privileges",
            "**Session",
            "**Screen",
            "**Power",
            "**Virtualization",
            "**Locale",
        ):
            assert idx[key] < idx["**CPU"]
        assert idx["**Disks"] < idx["**Network"] < idx["**Uptime"]


def test_tool_description_mentions_key_fields():
    from winremote.__main__ import GetSystemInfo

    doc = (GetSystemInfo.__doc__ or "").lower()
    for needle in (
        "host",
        "user",
        "privileges",
        "session",
        "gui",
        "screen",
        "power",
        "virtualization",
        "disks",
        "uptime",
        "locale",
    ):
        assert needle in doc, f"tool description missing {needle!r}"


class TestW7Compat:
    def test_effective_hypervisor_present_infers_yes_for_guest(self):
        # Win7 WMI has no HypervisorPresent; a detected guest still implies a hypervisor.
        assert sysinfo._effective_hypervisor_present(True, None) is True
        assert sysinfo._effective_hypervisor_present(True, False) is False
        assert sysinfo._effective_hypervisor_present(False, None) is None
        assert sysinfo._effective_hypervisor_present(None, None) is None

    def test_parse_legacy_disk_lines(self):
        text = (
            "\ufeff0|SCSI|Red Hat VirtIO SCSI Disk Device|68713989120\r\n"
            "junk line\r\n"
            "1|IDE|WDC WD6400AARS|640135028736\r\n"
            "2|USB|Bad size|nope\r\n"
        )
        disks = sysinfo._parse_legacy_disk_lines(text)
        assert len(disks) == 2
        assert disks[0] == {
            "DeviceID": "0",
            "FriendlyName": "Red Hat VirtIO SCSI Disk Device",
            "MediaType": "",
            "BusType": "SCSI",
            "Size": 68713989120,
        }
        assert disks[1]["FriendlyName"] == "WDC WD6400AARS" and disks[1]["Size"] == 640135028736
        assert sysinfo._parse_legacy_disk_lines("") == []
