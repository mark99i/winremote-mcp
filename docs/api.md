# API Reference

## Available Tools

WinRemote MCP provides 40+ tools organized into categories. All tools return structured responses with task IDs for monitoring.

## Desktop Control

### Snapshot
Capture screenshot with optional compression and window information.

**Parameters:**
- `quality` (int, 1-100): JPEG quality, default 85
- `max_width` (int): Resize width while preserving aspect ratio
- `monitor` (int): Monitor number (1, 2, etc.), default captures all

**Returns:**
- Base64 encoded JPEG image
- Window list with titles and positions
- UI element information

**Example:**
```json
{
  "tool": "Snapshot",
  "arguments": {
    "quality": 90,
    "max_width": 1920,
    "monitor": 1
  }
}
```

### Click
Perform mouse clicks at specified coordinates.

**Parameters:**
- `x` (int): X coordinate
- `y` (int): Y coordinate  
- `button` (str): "left", "right", or "middle", default "left"
- `clicks` (int): Number of clicks, default 1
- `action` (str): "click", "double", or "hover", default "click"

**Example:**
```json
{
  "tool": "Click", 
  "arguments": {
    "x": 500,
    "y": 300,
    "button": "left",
    "clicks": 2
  }
}
```

### Type
Type text at current cursor position or specified coordinates.

**Parameters:**
- `text` (str): Text to type
- `x` (int, optional): X coordinate to click before typing
- `y` (int, optional): Y coordinate to click before typing
- `interval` (float): Delay between keystrokes, default 0.01

### Scroll
Scroll vertically or horizontally.

**Parameters:**
- `x` (int): X coordinate for scroll center
- `y` (int): Y coordinate for scroll center
- `direction` (str): "up", "down", "left", "right"
- `clicks` (int): Number of scroll steps, default 3

### Move
Move mouse cursor or perform drag operations.

**Parameters:**
- `x` (int): Target X coordinate
- `y` (int): Target Y coordinate
- `drag` (bool): Whether to drag (hold button), default false
- `duration` (float): Movement duration in seconds, default 0.5

### Shortcut
Execute keyboard shortcuts.

**Parameters:**
- `keys` (str): Key combination (e.g., "ctrl+c", "alt+tab", "win+r")

**Examples:**
- `"ctrl+c"` - Copy
- `"alt+tab"` - Switch windows
- `"win+r"` - Run dialog
- `"ctrl+shift+esc"` - Task Manager

## Window Management

### FocusWindow
Bring a window to the foreground by title match.

**Parameters:**
- `title` (str): Window title (supports partial/fuzzy matching)

### MinimizeAll
Minimize all windows (equivalent to Win+D).

### App
Launch, focus, or resize applications.

**Parameters:**
- `action` (str): "launch", "focus", or "resize"
- `target` (str): Application name or executable path
- `width` (int, optional): Window width for resize
- `height` (int, optional): Window height for resize

## File Operations

### FileRead
Read text file contents.

**Parameters:**
- `path` (str): File path (supports environment variables)
- `encoding` (str): Text encoding, default "utf-8"

### FileWrite
Write content to a file.

**Parameters:**
- `path` (str): File path
- `content` (str): Content to write
- `encoding` (str): Text encoding, default "utf-8"
- `append` (bool): Append to file, default false

### FileList
List directory contents.

**Parameters:**
- `path` (str): Directory path
- `pattern` (str, optional): File pattern filter (e.g., "*.txt")
- `recursive` (bool): Include subdirectories, default false

### FileSearch
Search for files by name pattern.

**Parameters:**
- `path` (str): Search root directory
- `pattern` (str): File name pattern (supports wildcards)
- `recursive` (bool): Search subdirectories, default true

### FileDownload
Download file as base64 (for binary files).

**Parameters:**
- `path` (str): File path
- `max_size` (int): Maximum file size in bytes, default 10MB

### FileUpload
Upload file from base64 data.

**Parameters:**
- `path` (str): Destination file path
- `data` (str): Base64 encoded file content
- `overwrite` (bool): Overwrite existing file, default false

## System Administration

### Shell
Execute PowerShell commands.

**Parameters:**
- `command` (str): PowerShell command to execute
- `cwd` (str, optional): Working directory
- `timeout` (int): Timeout in seconds, default 30

### ListProcesses
List running processes with resource usage.

**Parameters:**
- `sort_by` (str): Sort field ("cpu", "memory", "name"), default "cpu"
- `limit` (int): Maximum number of processes, default 20

### KillProcess
Terminate a process by PID or name.

**Parameters:**
- `target` (str): Process PID (number) or name
- `force` (bool): Force kill, default false

### GetSystemInfo
Retrieve system information — first-contact identity/capability facts plus resource stats.

**Returns:**
- `System`: OS version/release and architecture
- `Host`: computer name (and DNS/FQDN suffix when it differs)
- `User`: current user as `DOMAIN\user` (or plain user on non-Windows)
- `Privileges`: whether the process is elevated, whether the user is in Administrators, and the Windows integrity level (e.g. `administrator — elevated, admin group: yes, integrity: High`; `administrator (UAC-limited) — not elevated, ...`; `standard user — ...`); on POSIX `root (elevated)` / `non-root`
- `Session`: current Windows session id, station name, state and derived GUI availability — e.g. `1 · Console · interactive · screen: unlocked · gui: yes`; `2 · RDP-Tcp#72 · disconnected · screen: n/a · gui: no (session disconnected)`; `1 · Console · interactive · screen: locked · gui: no (screen locked)`. `gui: yes` means an interactive unlocked desktop is available for Snapshot/click/type; check this before GUI calls on a session that may be disconnected or locked
- `Screen`: primary resolution, virtual desktop size and monitor count (when multiple/different), and DPI/scale (e.g. `1280x800 (primary), 1 monitor, DPI 96 (100%)`); `n/a (non-Windows)` on POSIX
- `Power`: power source and battery state — `AC (no battery)` (desktop/VM), `AC (battery 100%, fully charged)`, `AC (battery 80%, charging)`, `battery 43% (discharging, ~1h 20m left)`, `battery 5% (critical)`; useful for explaining sleep/disconnects on laptops
- `Virtualization`: whether this is a VM and its hypervisor type, plus the Windows `HypervisorPresent` flag — e.g. `yes — KVM/QEMU (Proxmox VE); hypervisor present: yes`, `no — physical (ASUSTeK COMPUTER INC. PRIME B650M-A); hypervisor present: yes`, `no — physical; hypervisor present: no`. Note: `hypervisor present: yes` on a physical machine means Hyper-V/WSL virtualization is enabled on the host; it does not make the machine a guest
- `Locale`: Windows UI/system/regional locale names with LCID mapping (`ru_RU`), ANSI/OEM/console code pages, Python's preferred encoding, and timezone (e.g. `UI ru_RU, system ru_RU, regional ru_RU; ANSI 1251 / OEM 866 / console 65001; Python utf-8; TZ UTC+03:00 (RTZ 2 (зима))`); non-Windows reports locale/encoding/timezone
- `CPU` usage and core count, `Memory` statistics
- `Disks`: **all** logical disks, one per line, each with media type (`SSD`, `HDD`, `likely SSD`, `likely HDD`, `CD/DVD`, `Removable`, `Network`), physical bus/model when available, usage and filesystem — e.g. `- C: SSD (SATA, ADATA SP900) — 89.8% (213.6GB / 237.9GB) [NTFS]`; `- D: likely HDD (SATA, WDC WD6400AARS-003BB1) — 96.5% (575.1GB / 596.2GB) [NTFS]`; `- C: likely SSD (SCSI, Red Hat VirtIO, TRIM) — 65.5% (41.4GB / 63.2GB) [NTFS]`; `- D: CD/DVD — 100.0% (836.7MB / 836.7MB) [CDFS]`. `SSD`/`HDD` are reported when the disk/controller exposes media type or seek-penalty; `likely` is used when inferred heuristically (e.g. TRIM support, NVMe/virtual bus, model hints) because the controller does not expose it
- `Network` counters, `Uptime` (with boot time)

### RegRead
Read Windows Registry value.

**Parameters:**
- `key` (str): Registry key path (e.g., "HKEY_LOCAL_MACHINE\\SOFTWARE\\...")
- `value` (str, optional): Value name (empty for default)

### RegWrite
Write Windows Registry value.

**Parameters:**
- `key` (str): Registry key path
- `value` (str): Value name
- `data` (str): Value data
- `type` (str): Value type ("REG_SZ", "REG_DWORD", etc.)

## Service Management

### ServiceList
List Windows services.

**Parameters:**
- `status` (str, optional): Filter by status ("running", "stopped", "all")

### ServiceStart
Start a Windows service.

**Parameters:**
- `name` (str): Service name

### ServiceStop
Stop a Windows service.

**Parameters:**
- `name` (str): Service name

## Scheduled Tasks

### TaskList
List Windows scheduled tasks.

**Parameters:**
- `folder` (str, optional): Task folder path, default "\"

### TaskCreate
Create a Windows scheduled task.

**Parameters:**
- `name` (str): Task name
- `command` (str): Command to execute
- `trigger` (str): When to run ("startup", "daily", "weekly", etc.)
- `user` (str, optional): User account, default current user

### TaskDelete
Delete a Windows scheduled task.

**Parameters:**
- `name` (str): Task name
- `folder` (str, optional): Task folder, default "\"

## Network Tools

### Ping
Ping a host to test connectivity.

**Parameters:**
- `host` (str): Hostname or IP address
- `count` (int): Number of ping attempts, default 4
- `timeout` (int): Timeout in seconds, default 5

### PortCheck
Check if a TCP port is open on a host.

**Parameters:**
- `host` (str): Hostname or IP address
- `port` (int): Port number
- `timeout` (int): Connection timeout, default 5

### NetConnections
List active network connections.

**Parameters:**
- `limit` (int): Maximum connections to return, default 50
- `filter` (str, optional): Filter by protocol ("tcp", "udp")

## Advanced Features

### OCR
Extract text from screen regions using OCR.

**Parameters:**
- `x1` (int): Top-left X coordinate
- `y1` (int): Top-left Y coordinate  
- `x2` (int): Bottom-right X coordinate
- `y2` (int): Bottom-right Y coordinate
- `lang` (str): OCR language, default "eng"

**Supported Languages:**
- `eng` - English
- `chi_sim` - Chinese Simplified
- `jpn` - Japanese
- `kor` - Korean
- Many more...

### ScreenRecord
Record screen activity as animated GIF.

**Parameters:**
- `duration` (int): Recording duration in seconds (2-10)
- `fps` (int): Frames per second, default 5
- `x` (int, optional): Recording region X
- `y` (int, optional): Recording region Y
- `width` (int, optional): Recording region width
- `height` (int, optional): Recording region height

### AnnotatedSnapshot
Take screenshot with numbered labels on interactive UI elements.

**Parameters:**
- `quality` (int): JPEG quality, default 85
- `max_width` (int, optional): Resize width

**Returns:**
- Annotated screenshot with red numbered labels
- List of UI elements with coordinates and descriptions

## Task Management

### GetRunningTasks
List all currently active tasks.

**Returns:**
- Task IDs and status for running/pending tasks
- Task start time and duration
- Task type and parameters

### GetTaskStatus
Get detailed information about a specific task.

**Parameters:**
- `task_id` (str, optional): Task ID to query (empty lists recent tasks)

### CancelTask
Cancel a running or pending task.

**Parameters:**
- `task_id` (str): Task ID to cancel

## Clipboard Operations

### GetClipboard
Read current clipboard content.

**Returns:**
- Text content from clipboard

### SetClipboard
Write content to clipboard.

**Parameters:**
- `text` (str): Text to copy to clipboard

## Notification System

### Notification
Display Windows toast notification.

**Parameters:**
- `title` (str): Notification title
- `message` (str): Notification message
- `duration` (int): Display duration in seconds, default 5

## Event Log

### EventLog
Read Windows Event Log entries.

**Parameters:**
- `log_name` (str): Log name ("System", "Application", "Security")
- `level` (str, optional): Filter by level ("Error", "Warning", "Information")
- `limit` (int): Maximum entries, default 10
- `hours` (int): Look back hours, default 24

## Authentication

For HTTP transport, include the Authorization header:

```http
Authorization: Bearer your-secret-key
```

The `/health` endpoint is always accessible without authentication.

## Error Responses

All tools return consistent error responses:

```json
{
  "success": false,
  "error": "Detailed error message",
  "task_id": "abc123"
}
```

## Response Format

Successful tool responses include:

```json
{
  "success": true,
  "result": "Tool-specific result data",
  "task_id": "abc123",
  "duration_ms": 150
}
```