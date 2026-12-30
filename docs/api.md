# API Reference

## Available Tools

WinRemote MCP provides 40+ tools organized into categories. All tools return structured responses with task IDs for monitoring.

## Desktop Control

### Snapshot
Capture screenshot with optional compression and window information.

**Parameters:**
- `quality` (int, 1-100): JPEG quality, default 75
- `max_width` (int): Max output width in pixels while preserving aspect ratio; default **0 = native resolution** (no downscale; e.g. `1920` to downscale)
- `monitor` (int): Monitor number (1, 2, etc.), default captures all
- `window` (int): Window handle to capture; captures the on-screen area of that window
- `region` (list `[x, y, w, h]`): Screen region to capture in absolute screen coordinates (mutually exclusive with `window`)
- `grid` (bool): Overlay a coordinate grid whose labels are screen coordinates, default false
- `grid_step` (int): Grid step in screen pixels, default 100
- `save_path` (str): Save the screenshot (after scaling/grid) to this path on the Windows host;
  `.png` writes PNG, `.jpg`/`.jpeg` writes JPEG, a directory/trailing slash creates a timestamped file
- `uia` (bool): Enumerate interactive elements via UI Automation, default true.
  Set false only if UIA causes problems (slow/hangs/app not supported); false
  uses the legacy Win32 child-window enumeration.

**Returns:**
- Base64 encoded JPEG image
- Window list with titles and positions
- Interactive elements: with UIA (default) name, control type (programmatic and
  localized), class, automation id, tooltip and center coordinates; with
  `uia=false` the legacy Win32 class/text list (UIA failures automatically fall
  back to Win32 and are noted in the output)
- Screenshot info: captured screen region, native and rendered image sizes, scale factor and
  screen-to-image coordinate mapping, grid step and saved file path/size (so downscaled images
  can be mapped back to screen coordinates honestly)

**Example:**
```json
{
  "tool": "Snapshot",
  "arguments": {
    "quality": 90,
    "max_width": 1920,
    "region": [0, 0, 1920, 1080],
    "grid": true,
    "save_path": "C:\\Temp\\snapshot.jpg"
  }
}
```

### Click
Perform mouse clicks at specified coordinates. The reply also reports the UI
element under the point when it can be determined (best-effort UI Automation
hit-test with Win32 fallback and a short timeout).

**Parameters:**
- `x` (int): X coordinate
- `y` (int): Y coordinate  
- `button` (str): "left", "right", or "middle", default "left"
- `action` (str): "click", "double", or "hover", default "click"

**Example:**
```json
{
  "tool": "Click", 
  "arguments": {
    "x": 500,
    "y": 300,
    "button": "left",
    "action": "double"
  }
}
```

### HitTest
Describe the UI element under a screen point (read-only).

Uses Windows UI Automation (`comtypes` + `UIAutomationCore`, `ElementFromPoint`)
and walks a short ancestor chain with the Control View walker. Falls back to a
plain Win32 window hit-test when UIA is unavailable or times out; the reply then
contains a `note` with the fallback reason.

**Parameters:**
- `x` (int): X coordinate in screen pixels
- `y` (int): Y coordinate in screen pixels

**Returns:**
- Element name, control type (programmatic and localized), class, automation id,
  tooltip/help text, accelerator key, bounding rectangle and center,
  enabled/offscreen flags, hwnd, pid, owning window and ancestor chain
- `source`: `uia` or `win32` fallback

**Example:**
```json
{
  "tool": "HitTest",
  "arguments": {
    "x": 500,
    "y": 300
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
Launch an application or inspect/control its window.

Window actions (`switch`, `resize`, `maximize`, `minimize`, `close`, `state`)
accept a `handle` or a `name` (fuzzy window title). Every action reports the
resulting window state: handle, title, class, pid, rect, and minimized /
maximized / visible / foreground flags.

**Parameters:**
- `action` (str): "launch", "switch", "resize", "maximize", "minimize", "close", or "state"
- `name` (str): Application name/path (launch) or window title (window actions)
- `args` (str, optional): Command-line arguments (launch only)
- `handle` (int, optional): Window handle (overrides `name` for window actions)
- `width` (int, optional): New width in pixels for resize (must be > 0)
- `height` (int, optional): New height in pixels for resize (must be > 0)

**Notes:**
- `launch` waits up to 8 s for the new window and returns its pid and state.
- `resize` returns the actual rect after `MoveWindow` (not just the requested size).
- `close` sends `WM_CLOSE` and waits 1 s; if the window stays open (e.g. a save
  prompt) it reports that together with the current state.

## File Operations

**Path resolution:** relative paths in file tools resolve against `%TEMP%` (the same
default working directory as Shell), **not** the server process cwd; absolute paths
are recommended. `~` and environment variables (`%VAR%` / `$VAR`) are expanded.
File-tool errors include the resolved path and an actionable hint (e.g. an example
absolute Windows path); missing/non-directory paths raise a `ToolError`.

### FileRead
Read text file contents (or base64 for binary files).

**Parameters:**
- `path` (str): File path (supports environment variables; absolute recommended; relative paths resolve against `%TEMP%`)
- `encoding` (str, optional): Text encoding, default `"utf-8"`; `"auto"` is an alias. With the default/`"auto"`, UTF-8, UTF-16 and UTF-32 BOMs are auto-detected and stripped. Explicit encodings (e.g. `"cp1251"`, `"utf-16-le"`) are used as-is. Use `"binary"` for base64 output (no BOM handling).
- `offset` (int): Lines to skip in text mode (0 = start), or byte offset in binary mode, default 0
- `limit` (int): Max lines to return in text mode (0 = all), or max bytes in binary mode, default 0

With `offset`/`limit`, text output starts with `[lines N-M of T]` and ends with a
`next offset=...` hint while more lines remain. Plain text reads are still capped at 100KB.

### FileWrite
Write content to a file (text; parent directories are created).

**Parameters:**
- `path` (str): File path (absolute recommended; relative paths resolve against `%TEMP%`); `~`/env vars expanded
- `content` (str): Content to write
- `encoding` (str): Text encoding, default "utf-8"
- `append` (bool): Append to file, default false
- `newline` (str): Line ending control: "" = content as-is (default), "lf" = `\n`, "crlf" = `\r\n`, "native" = OS line ending

### FileList
List directory contents with size and modification date, with filtering,
sorting and pagination (so large directories don't flood the output).

**Parameters:**
- `path` (str): Directory path, default "." (relative paths resolve against `%TEMP%`; absolute recommended)
- `show_hidden` (bool): Include dot-prefixed hidden entries, default false
- `recursive` (bool): Include subdirectories recursively, default false
- `full_paths` (bool): Show full paths instead of names, default true
- `limit` (int): Max entries to show, default **100** (`0` = all)
- `offset` (int): Entries to skip after filtering/sorting, default 0
- `sort_by` (str): `"name"` (default), `"mtime"`, or `"size"`
- `newest_first` (bool): Reverse the sort order — mtime: newest first, size: largest first, name: reverse alphabetical (default false)
- `pattern` (str): Case-insensitive filter — glob (`*`, `?`, `[...]`) against entry name (and relative path when it contains `/` or `\`), or plain substring; e.g. `*.log`, `report*`, `sub/*.txt`

Output starts with a metadata line
`[dir: ...; entries: N; showing A-B of N; sort=...; scope=...; pattern=...]`,
then a table. When more entries remain, a footer
`[... K more; next offset=...]` is appended. `offset` past the end returns a
hint (`use offset 0..N-1`). Empty directories return `Directory is empty.`;
missing/non-directory paths raise a `ToolError` with the resolved path and an
absolute-path hint.

### FileSearch
Search for files by glob pattern.

**Parameters:**
- `pattern` (str): Glob pattern (e.g., "*.py", "report*")
- `path` (str): Search root directory, default "." (relative paths resolve against `%TEMP%`; absolute recommended)
- `recursive` (bool): Search subdirectories, default false (opt-in; output states the scope)
- `limit` (int): Max results to list, default 50 (`0` = all)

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

### FileTransfer
Get an HTTP URL to download a Windows file or upload a file to Windows via
`curl` (no file content in the MCP response).

**Parameters:**
- `mode` (str): `"download"` (GET/HEAD/Range the URL to download the Windows file) or `"upload"` (PUT or POST the raw body to the URL to write the Windows file)
- `path` (str): **Absolute** Windows file path (`%TEMP%` and `~` are expanded); for upload the existing file is overwritten and parent directories are created (must be a file path, not a directory)
- `sha256` (bool | str, optional): SHA-256 handling. Default: `false` for download (hashing a large file before returning the URL can be slow), `true` for upload (hashed while receiving; returned in the HTTP response). `true`/`false` includes or skips the computed checksum; a 64-char hex string is treated as the **expected SHA-256**: download fails before issuing the URL on mismatch; upload verifies while receiving and returns HTTP `422` on mismatch (the id stays valid for a retry and the destination is left untouched).

**Notes:**
- The tool returns the full URL (`http://<ip>:<port>/mcp/file-dl/<id>` or
  `/mcp/file-upl/<id>`) with the interface IP that served the latest `/mcp`
  request, plus TTL, size / free space and a `curl` example.
- Ids are random (`uuid4().hex`), live in memory only, and expire after 6 hours
  or on MCP restart. **Download** URLs are reusable until expiry: `HEAD`,
  `Range`/resume (`curl -C -`) and repeated `GET`s work. **Upload** URLs are
  single-use: the id is consumed after a successful write (`404` afterwards);
  retries are allowed after failures and after an expected-hash mismatch.
- File URLs require no Bearer auth (the id is the capability); the IP allowlist
  still applies. Requires streamable-http transport (not stdio).
- `download`: `curl -fsSL -o "<file>" "<url>"` (add `-C -` to resume);
  `upload`: `curl -fsS -T "<local>" "<url>"` (PUT) or
  `curl -fsS --data-binary @<local> "<url>"` (POST). A successful upload
  returns JSON `{status, path, bytes, sha256?, free, free_human}`.
- `FileDownload`/`FileUpload` remain available as legacy inline-base64 tools.

## System Administration

### Shell
Execute a command using the selected Windows shell backend.

**Parameters:**
- `command` (str): Command to execute (PowerShell syntax for `ps`/`ps7`, cmd.exe syntax for `cmd`)
- `timeout` (int | null, optional): Command execution timeout in seconds. Defaults to **30** for foreground calls and **90** for background calls (`background=true`); `0` means no command timeout. Slot/queue wait is not counted.
- `cwd` (str, optional): Working directory to run in; defaults to **AppData temp** (`%LOCALAPPDATA%\Temp`; falls back to `%TEMP%`/`%TMP%` if unavailable); `~`/env vars expanded
- `backend` (str, optional): `ps` (Windows PowerShell 5.1, default), `ps7` (PowerShell 7 / `pwsh`), or `cmd` (`cmd.exe`)
- `utf8_defaults` (bool, optional): When `true`, PowerShell file cmdlets and redirections default to UTF-8 (`Out-File`, `Set-Content`, `Add-Content`, `Get-Content`) and the **console output code page is switched to UTF-8** (`chcp 65001` + `[Console]::OutputEncoding=[Text.Encoding]::UTF8`), so CJK, emoji and typographic characters (`中文 测试`, `✅`, `—`, `∑ ≈ ± → ✓`) survive on legacy-CP consoles. Default `false` keeps native PowerShell defaults. Requires PowerShell 3.0+ (`ps`/`ps7`); PowerShell 2.0 and `cmd` raise a clear error. Note: the console code page is shared and persists for subsequent Shell calls until changed back.
- `background` (bool, optional): When `true`, start the command in the background and return immediately with its task ID. Use `GetTaskStatus(task_id)` for status/stdout/stderr and `CancelTask(task_id)` to stop the process tree. Default `false`.

**Notes:**
- `ps`/`ps7` run with `-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass` and pass the command via `-EncodedCommand` (base64 UTF-16LE). Commands that prompt for input (`Read-Host`, etc.) fail under `-NonInteractive`.
- `ps7` is located by explicit install paths (`C:\Program Files\PowerShell\7\pwsh.exe`, etc.), not `PATH`; it requires PowerShell 7 to be installed. `ps` explicitly resolves native Windows PowerShell 5.1 (`C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe`).
- `cmd` runs `cmd.exe /d /c` with a raw command line and preserves native exit codes. UNC working directories are handled with `pushd` (cmd cannot `cd /d` to a UNC path).
- PowerShell CLIXML progress noise and ANSI escapes are stripped from stderr; errors/warnings are returned as readable text under `[STDERR]`.
- Encoding: Shell output is decoded from UTF-8 / console code page / CP866 / CP1251 automatically; Windows system-wide UTF-8 is not required. With `utf8_defaults=true`, PowerShell 5.1 writes UTF-8 **with BOM**, PowerShell 7 writes UTF-8 without BOM, and `Get-Content` defaults to UTF-8. PowerShell 2.0 has no `$PSDefaultParameterValues`, so `utf8_defaults=true` fails on PS2.0 (use explicit `-Encoding UTF8` or BOM files); `cmd` output is decoded from its native code page (usually CP866).
- **Foreground MCP tool timeout:** foreground calls wait up to `WINREMOTE_MCP_TOOL_TIMEOUT_MS` (default 59000 ms, `0` disables). If it expires, the command keeps running and the response is a normal result containing `MCP tool timeout expired after Ns; task id: <id> ...` (plus partial stdout/stderr if available); continue with `GetTaskStatus` / `CancelTask`.
- **Command timeout / errors:** when the `timeout` argument fires, the process tree is killed and a `ToolError` is raised whose text includes any partial stdout/stderr and `Command timed out after Ns` (no task ID in the error). Unexpected execution errors likewise raise a `ToolError` with partial stdout/stderr.
- Non-zero exit codes are reported as `[Exit code: N]` in the normal result text (not raised as tool errors); the task status is `failed` with `exit_code` and stored stdout/stderr.
- **Exit codes with `ps`/`ps7`:** PowerShell normally returns 0/1 for native failures; Shell appends a postlude that propagates a non-zero `$LASTEXITCODE` left by the command (`if ($LASTEXITCODE -ne $null -and $LASTEXITCODE -ne 0) { exit $LASTEXITCODE }`). So `cmd /c "echo hi & exit 5"` reports `[Exit code: 5]`, not `1`. For an exact code, end the command with the native command or `exit $LASTEXITCODE`; commands ending with `exit N` keep `N`. `cmd` backend returns native codes directly.
- Background and foreground Shell calls share the SHELL semaphore pool (`CATEGORY_LIMITS_SHELL`, default 10); background tasks queue as `pending` when the pool is full.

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
Record the screen (full virtual desktop, monitor, window or region) as an animated GIF.

**Parameters:**
- `duration` (float): Recording length in seconds, default 3 (clamped to 0.1–10)
- `fps` (int): Frames per second, default 5 (clamped to 1–15)
- `monitor` (int): 0 = full virtual desktop (default), 1/2/3 = specific monitor; ignored when `window` or `region` is set
- `window` (int): Window handle to capture (as listed in Snapshot); captures its on-screen area; mutually exclusive with `region`
- `region` (list `[x, y, w, h]` | str): Screen region in absolute screen coordinates (list or `"x,y,w,h"` string); mutually exclusive with `window`
- `max_width` (int): Max output GIF width in pixels, default 800; `0` = native resolution
- `cursor` (bool): Draw the mouse cursor arrow into each frame, default true (when the cursor position is available)
- `save_path` (str): Save the GIF on the Windows host; `.gif` is enforced, a directory/trailing slash creates `screenrecord-YYYYmmdd-HHMMSS.gif` inside it, parent dirs are created

**Returns:**
- Animated GIF image (`image/gif`)
- Text summary: target (`full desktop`, `monitor N`, `window [hwnd] 'title'`, `region x=.. y=.. w=.. h=..`), native and output sizes, scale, playback duration (requested shown when it differs, e.g. a single-frame minimum), frame count (captured → GIF frames when identical frames are merged by the GIF optimizer), GIF size, cursor flag and saved path:
  ```
  Recorded 1.00s at 5fps — 5 frames, GIF 123.4KB
  target: region x=100 y=100 w=400 h=300; native 400x300 → 400x300 (scale 1.000); cursor: yes
  Saved: C:\Temp\rec.gif (126361 bytes)
  ```
  For a mostly static screen the optimizer may collapse identical frames (duration is preserved), e.g. `Recorded 1.00s at 3fps — 3 captured → 1 GIF frame, GIF 108.5KB`.

The capture rectangle is fixed at recording start (a moving window is not followed). If capture fails (e.g. disconnected/locked session), ScreenRecord reconnects the session once and retries, like Snapshot/AnnotatedSnapshot; check `GetSystemInfo`'s `Session`/`gui` fields before GUI work. Area outside the virtual screen is clipped to it; errors name the bad region/window/monitor.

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
List all currently active (running/pending) tasks, including Shell tasks with PID and command.

**Returns:**
- Task IDs and status (`pending` / `running`) for active tasks
- Duration with units (e.g. `1.49s`, `12ms`)
- Task type; for Shell also PID and command

### GetTaskStatus
Get detailed information about a specific task, or list recent tasks when `task_id` is empty.

**Parameters:**
- `task_id` (str, optional): Task ID to query; accepts a raw ID, `task:<id>` or `[task:<id>] ...` (empty lists recent tasks).

**Returns (JSON):**
- Common fields: `task_id`, `tool_name`, `category`, `status` (`pending` / `running` / `completed` / `failed` / `timed_out` / `cancelled`), `duration` (human-readable with units: `"1.49s"`, `"12ms"`, `"0ms"`), `duration_ms` (integer milliseconds; `null` while pending), `error`.
- For Shell tasks: `command`, `backend`, `background`, `pid`, `exit_code`, `stdout`, `stderr` (stdout/stderr include partial output while running; each stream is capped at 100 KB with a `[... truncated at 100KB]` marker).
- For other tools (Snapshot, FileRead, ListProcesses, …): `output` (text result; for image+text results, text parts plus `[image: <mime>]` markers — base64 image data is not duplicated), `images` (number of image parts), `output_truncated` (bool; `output` is capped at 100 KB with `[... truncated at 100KB]`). So `GetTaskStatus` for a Snapshot task shows the text summary and image count, not just metadata.

### CancelTask
Stop a running or pending task. For Shell tasks this terminates the process tree (including child processes) and records partial stdout/stderr; pending Shell tasks are cancelled before start. For non-Shell tasks the legacy cancellation flag behaviour is preserved.

**Parameters:**
- `task_id` (str): Task ID to stop; accepts a raw ID, `task:<id>` or `[task:<id>] ...`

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
