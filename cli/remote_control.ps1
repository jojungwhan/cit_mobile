<#
.SYNOPSIS
  DPI-aware (PerMonitorAwareV2) Windows computer-use helper for inspecting and driving
  an ALREADY-AUTHENTICATED RustDesk remote session window on the operator PC.

  Safety guards (Pilot 1.0 R6 / R7 / KRW 0):
  - Input actions ONLY target a window whose title matches `*Remote Desktop - RustDesk*`.
  - Never stores, replays, or bypasses passwords, 2FA codes, or Android unlock PINs.
  - Screenshots should only be written to temporary/scratch paths (never committed to Git).
.EXAMPLE
  .\cli\remote_control.ps1 status
  .\cli\remote_control.ps1 screenshot -OutPath $env:TEMP\rd.png
  .\cli\remote_control.ps1 click -X 640 -Y 480
  .\cli\remote_control.ps1 drag -X1 640 -Y1 700 -X2 640 -Y2 250
  .\cli\remote_control.ps1 type -Text "압구정동"
  .\cli\remote_control.ps1 key -Key Backspace
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet('status', 'focus', 'screenshot', 'click', 'double-click', 'right-click', 'drag', 'scroll', 'type', 'type-ascii', 'key')]
    [string]$Action,

    [Parameter()][string]$WindowPattern = '*Remote Desktop - RustDesk*',
    [Parameter()][switch]$AllowMainWindow,
    [Parameter()][string]$OutPath = '',
    [Parameter()][string]$CropRect = '',
    [Parameter()][int]$X = 0,
    [Parameter()][int]$Y = 0,
    [Parameter()][int]$X1 = 0,
    [Parameter()][int]$Y1 = 0,
    [Parameter()][int]$X2 = 0,
    [Parameter()][int]$Y2 = 0,
    [Parameter()][int]$Steps = 18,
    [Parameter()][int]$Delta = -360,
    [Parameter()][string]$Text = '',
    [Parameter()][ValidateSet('Enter', 'Backspace', 'Escape', 'Tab', 'Home', 'Back', 'Up', 'Down', 'Left', 'Right', 'CtrlA', 'Delete', 'F11')][string]$Key = 'Enter',
    [Parameter()][switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

public class CitRemoteUi {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }

    [StructLayout(LayoutKind.Sequential)]
    public struct INPUT {
        public uint type;
        public InputUnion U;
    }

    [StructLayout(LayoutKind.Explicit)]
    public struct InputUnion {
        [FieldOffset(0)] public MOUSEINPUT mi;
        [FieldOffset(0)] public KEYBDINPUT ki;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct MOUSEINPUT {
        public int dx;
        public int dy;
        public uint mouseData;
        public uint dwFlags;
        public uint time;
        public IntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct KEYBDINPUT {
        public ushort wVk;
        public ushort wScan;
        public uint dwFlags;
        public uint time;
        public IntPtr dwExtraInfo;
    }

    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hWnd, IntPtr hdcBlt, uint nFlags);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);
    [DllImport("user32.dll")] public static extern uint MapVirtualKey(uint uCode, uint uMapType);
    [DllImport("user32.dll")] public static extern short VkKeyScan(char ch);

    public const uint INPUT_MOUSE = 0;
    public const uint INPUT_KEYBOARD = 1;
    public const uint MOUSEEVENTF_LEFTDOWN = 0x0002;
    public const uint MOUSEEVENTF_LEFTUP = 0x0004;
    public const uint MOUSEEVENTF_RIGHTDOWN = 0x0008;
    public const uint MOUSEEVENTF_RIGHTUP = 0x0010;
    public const uint MOUSEEVENTF_WHEEL = 0x0800;
    public const uint KEYEVENTF_KEYUP = 0x0002;
    public const uint KEYEVENTF_UNICODE = 0x0004;

    public static List<string[]> ListRustDeskWindows(HashSet<uint> pids) {
        var list = new List<string[]>();
        EnumWindows((hWnd, lParam) => {
            uint wpid = 0;
            GetWindowThreadProcessId(hWnd, out wpid);
            if (pids.Contains(wpid) && IsWindowVisible(hWnd)) {
                var sb = new StringBuilder(512);
                GetWindowText(hWnd, sb, 512);
                RECT r;
                GetWindowRect(hWnd, out r);
                list.Add(new string[] {
                    hWnd.ToInt64().ToString(),
                    wpid.ToString(),
                    IsIconic(hWnd).ToString(),
                    r.Left.ToString(), r.Top.ToString(), r.Right.ToString(), r.Bottom.ToString(),
                    sb.ToString()
                });
            }
            return true;
        }, IntPtr.Zero);
        return list;
    }

    private static void SendMouseFlag(uint flag, uint mouseData = 0) {
        var inp = new INPUT[1];
        inp[0].type = INPUT_MOUSE;
        inp[0].U.mi.dwFlags = flag;
        inp[0].U.mi.mouseData = mouseData;
        SendInput(1, inp, Marshal.SizeOf(typeof(INPUT)));
    }

    public static void ClickAt(int screenX, int screenY, bool rightClick, bool doubleClick) {
        SetCursorPos(screenX, screenY);
        Thread.Sleep(50);
        uint down = rightClick ? MOUSEEVENTF_RIGHTDOWN : MOUSEEVENTF_LEFTDOWN;
        uint up = rightClick ? MOUSEEVENTF_RIGHTUP : MOUSEEVENTF_LEFTUP;
        SendMouseFlag(down);
        Thread.Sleep(35);
        SendMouseFlag(up);
        if (doubleClick) {
            Thread.Sleep(70);
            SendMouseFlag(down);
            Thread.Sleep(35);
            SendMouseFlag(up);
        }
    }

    public static void DragBetween(int x1, int y1, int x2, int y2, int steps) {
        if (steps < 4) steps = 4;
        SetCursorPos(x1, y1);
        Thread.Sleep(60);
        SendMouseFlag(MOUSEEVENTF_LEFTDOWN);
        Thread.Sleep(40);
        for (int i = 1; i <= steps; i++) {
            int cx = x1 + (int)Math.Round((x2 - x1) * (i / (double)steps));
            int cy = y1 + (int)Math.Round((y2 - y1) * (i / (double)steps));
            SetCursorPos(cx, cy);
            Thread.Sleep(18);
        }
        Thread.Sleep(30);
        SendMouseFlag(MOUSEEVENTF_LEFTUP);
    }

    public static void ScrollAt(int screenX, int screenY, int delta) {
        SetCursorPos(screenX, screenY);
        Thread.Sleep(40);
        SendMouseFlag(MOUSEEVENTF_WHEEL, unchecked((uint)delta));
    }

    public static void SendVk(ushort vk, bool ctrl, bool alt) {
        var list = new List<INPUT>();
        Action<ushort, bool> addKey = (k, up) => {
            var inp = new INPUT();
            inp.type = INPUT_KEYBOARD;
            inp.U.ki.wVk = k;
            inp.U.ki.wScan = (ushort)MapVirtualKey(k, 0);
            uint flags = up ? KEYEVENTF_KEYUP : 0;
            if (k == 0x25 || k == 0x26 || k == 0x27 || k == 0x28 || k == 0x2E) flags |= 0x0001; // EXTENDEDKEY
            inp.U.ki.dwFlags = flags;
            list.Add(inp);
        };
        if (ctrl) addKey(0x11, false);
        if (alt) addKey(0x12, false);
        addKey(vk, false);
        addKey(vk, true);
        if (alt) addKey(0x12, true);
        if (ctrl) addKey(0x11, true);
        var arr = list.ToArray();
        SendInput((uint)arr.Length, arr, Marshal.SizeOf(typeof(INPUT)));
    }

    public static void TypeAsciiScan(string text) {
        foreach (char ch in text) {
            short res = VkKeyScan(ch);
            if (res == -1) continue;
            ushort vk = (ushort)(res & 0xFF);
            bool shift = (res & 0x0100) != 0;
            bool ctrl = (res & 0x0200) != 0;
            bool alt = (res & 0x0400) != 0;
            var list = new List<INPUT>();
            Action<ushort, bool> addKey = (k, up) => {
                var inp = new INPUT();
                inp.type = INPUT_KEYBOARD;
                inp.U.ki.wVk = k;
                inp.U.ki.wScan = (ushort)MapVirtualKey(k, 0);
                inp.U.ki.dwFlags = up ? KEYEVENTF_KEYUP : 0;
                list.Add(inp);
            };
            if (shift) addKey(0x10, false);
            if (ctrl) addKey(0x11, false);
            if (alt) addKey(0x12, false);
            addKey(vk, false);
            addKey(vk, true);
            if (alt) addKey(0x12, true);
            if (ctrl) addKey(0x11, true);
            if (shift) addKey(0x10, true);
            var arr = list.ToArray();
            SendInput((uint)arr.Length, arr, Marshal.SizeOf(typeof(INPUT)));
            Thread.Sleep(28);
        }
    }

    public static void TypeUnicode(string text) {
        foreach (char ch in text) {
            var arr = new INPUT[2];
            arr[0].type = INPUT_KEYBOARD;
            arr[0].U.ki.wScan = (ushort)ch;
            arr[0].U.ki.dwFlags = KEYEVENTF_UNICODE;
            arr[1].type = INPUT_KEYBOARD;
            arr[1].U.ki.wScan = (ushort)ch;
            arr[1].U.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP;
            SendInput(2, arr, Marshal.SizeOf(typeof(INPUT)));
            Thread.Sleep(20);
        }
    }
}
"@

[CitRemoteUi]::SetProcessDpiAwarenessContext([IntPtr](-4)) | Out-Null

function Get-RustDeskWindows {
    $pidSet = New-Object 'System.Collections.Generic.HashSet[uint32]'
    Get-Process | Where-Object { $_.ProcessName -like '*rustdesk*' } | ForEach-Object { [void]$pidSet.Add([uint32]$_.Id) }
    $raw = [CitRemoteUi]::ListRustDeskWindows($pidSet)
    $out = @()
    foreach ($row in $raw) {
        $l = [int]$row[3]; $t = [int]$row[4]; $r = [int]$row[5]; $b = [int]$row[6]
        $out += [PSCustomObject]@{
            Hwnd      = [IntPtr]([long]$row[0])
            Pid       = [int]$row[1]
            Minimized = ($row[2] -eq 'True')
            Left      = $l
            Top       = $t
            Right     = $r
            Bottom    = $b
            Width     = ($r - $l)
            Height    = ($b - $t)
            Title     = $row[7]
        }
    }
    return ,$out
}

function Select-TargetWindow {
    param([bool]$RequireRemoteSession)
    $wins = Get-RustDeskWindows
    $match = $wins | Where-Object { $_.Title -like $WindowPattern } | Select-Object -First 1
    if ($null -eq $match -and (-not $RequireRemoteSession) -and $AllowMainWindow) {
        $match = $wins | Where-Object { $_.Title -like '*RustDesk*' } | Select-Object -First 1
    }
    if ($null -eq $match) {
        $titles = ($wins | ForEach-Object { "'$($_.Title)'" }) -join ', '
        throw "No matching RustDesk remote session window found for pattern '$WindowPattern'. Visible RustDesk windows: [$titles]. Connect to the CIT Desktop (423954236) in RustDesk first."
    }
    return $match
}

function Focus-TargetWindow {
    param([Parameter(Mandatory = $true)]$Win)
    if ($Win.Minimized) {
        [CitRemoteUi]::ShowWindow($Win.Hwnd, 9) | Out-Null
        Start-Sleep -Milliseconds 350
    }
    [CitRemoteUi]::SetForegroundWindow($Win.Hwnd) | Out-Null
    Start-Sleep -Milliseconds 200
    $r = New-Object CitRemoteUi+RECT
    [CitRemoteUi]::GetWindowRect($Win.Hwnd, [ref]$r) | Out-Null
    return [PSCustomObject]@{
        Hwnd   = $Win.Hwnd
        Left   = $r.Left
        Top    = $r.Top
        Right  = $r.Right
        Bottom = $r.Bottom
        Width  = ($r.Right - $r.Left)
        Height = ($r.Bottom - $r.Top)
        Title  = $Win.Title
    }
}

if ($Action -eq 'status') {
    $wins = Get-RustDeskWindows
    [ordered]@{
        remote_session_open = (@($wins | Where-Object { $_.Title -like $WindowPattern }).Count -gt 0)
        windows             = $wins
    } | ConvertTo-Json -Depth 4
    exit 0
}

$needsRemoteOnly = ($Action -notin @('status', 'screenshot', 'focus'))
$target = Select-TargetWindow -RequireRemoteSession:$needsRemoteOnly
$focused = Focus-TargetWindow -Win $target

switch ($Action) {
    'focus' {
        $focused | ConvertTo-Json -Depth 3
    }

    'screenshot' {
        if ([string]::IsNullOrWhiteSpace($OutPath)) {
            throw 'Provide -OutPath (use a temp or scratch path, never inside Git).'
        }
        $dir = Split-Path -Parent $OutPath
        if (-not [string]::IsNullOrWhiteSpace($dir) -and (-not (Test-Path -LiteralPath $dir))) {
            New-Item -ItemType Directory -Path $dir -Force | Out-Null
        }
        $bmp = New-Object System.Drawing.Bitmap($focused.Width, $focused.Height)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        try {
            $hdc = $g.GetHdc()
            try {
                $ok = [CitRemoteUi]::PrintWindow($focused.Hwnd, $hdc, 2)
            } finally {
                $g.ReleaseHdc($hdc)
            }
            if (-not $ok) {
                $g.CopyFromScreen($focused.Left, $focused.Top, 0, 0, (New-Object System.Drawing.Size($focused.Width, $focused.Height)))
            }
        } finally {
            $g.Dispose()
        }
        if (-not [string]::IsNullOrWhiteSpace($CropRect)) {
            $cp = $CropRect -split ','
            if ($cp.Length -eq 4) {
                $cx = [Math]::Max(0, [int]$cp[0])
                $cy = [Math]::Max(0, [int]$cp[1])
                $cw = [Math]::Min($bmp.Width - $cx, [int]$cp[2])
                $ch = [Math]::Min($bmp.Height - $cy, [int]$cp[3])
                $rect = New-Object System.Drawing.Rectangle($cx, $cy, $cw, $ch)
                $cropped = $bmp.Clone($rect, $bmp.PixelFormat)
                $bmp.Dispose()
                $bmp = $cropped
            }
        }
        $bmp.Save($OutPath, [System.Drawing.Imaging.ImageFormat]::Png)
        $bmp.Dispose()
        [ordered]@{
            out_path = $OutPath
            title    = $focused.Title
            width    = $focused.Width
            height   = $focused.Height
            left     = $focused.Left
            top      = $focused.Top
        } | ConvertTo-Json -Depth 3
    }

    { $_ -in @('click', 'double-click', 'right-click') } {
        $sx = $focused.Left + $X
        $sy = $focused.Top + $Y
        if (-not $DryRun) {
            [CitRemoteUi]::ClickAt($sx, $sy, ($Action -eq 'right-click'), ($Action -eq 'double-click'))
        }
        [ordered]@{ action = $Action; rel_x = $X; rel_y = $Y; screen_x = $sx; screen_y = $sy; dry_run = [bool]$DryRun } | ConvertTo-Json -Compress
    }

    'drag' {
        $sx1 = $focused.Left + $X1; $sy1 = $focused.Top + $Y1
        $sx2 = $focused.Left + $X2; $sy2 = $focused.Top + $Y2
        if (-not $DryRun) {
            [CitRemoteUi]::DragBetween($sx1, $sy1, $sx2, $sy2, $Steps)
        }
        [ordered]@{ action = 'drag'; from = @($X1, $Y1); to = @($X2, $Y2); dry_run = [bool]$DryRun } | ConvertTo-Json -Compress
    }

    'scroll' {
        $sx = $focused.Left + $X; $sy = $focused.Top + $Y
        if (-not $DryRun) {
            [CitRemoteUi]::ScrollAt($sx, $sy, $Delta)
        }
        [ordered]@{ action = 'scroll'; rel_x = $X; rel_y = $Y; delta = $Delta; dry_run = [bool]$DryRun } | ConvertTo-Json -Compress
    }

    'type' {
        if ([string]::IsNullOrEmpty($Text)) { throw 'Provide -Text to type.' }
        if (-not $DryRun) {
            [CitRemoteUi]::TypeUnicode($Text)
        }
        # Never echo typed text in output logs (Section 05 privacy)
        [ordered]@{ action = 'type'; length = $Text.Length; dry_run = [bool]$DryRun } | ConvertTo-Json -Compress
    }

    'type-ascii' {
        if ([string]::IsNullOrEmpty($Text)) { throw 'Provide -Text to type.' }
        if (-not $DryRun) {
            [CitRemoteUi]::TypeAsciiScan($Text)
        }
        # Never echo typed text in output logs (Section 05 privacy)
        [ordered]@{ action = 'type-ascii'; length = $Text.Length; dry_run = [bool]$DryRun } | ConvertTo-Json -Compress
    }

    'key' {
        $vkMap = @{
            Enter     = @{ vk = 0x0D; ctrl = $false; alt = $false }
            Backspace = @{ vk = 0x08; ctrl = $false; alt = $false }
            Escape    = @{ vk = 0x1B; ctrl = $false; alt = $false }
            Tab       = @{ vk = 0x09; ctrl = $false; alt = $false }
            Delete    = @{ vk = 0x2E; ctrl = $false; alt = $false }
            Up        = @{ vk = 0x26; ctrl = $false; alt = $false }
            Down      = @{ vk = 0x28; ctrl = $false; alt = $false }
            Left      = @{ vk = 0x25; ctrl = $false; alt = $false }
            Right     = @{ vk = 0x27; ctrl = $false; alt = $false }
            CtrlA     = @{ vk = 0x41; ctrl = $true;  alt = $false }
            F11       = @{ vk = 0x7A; ctrl = $false; alt = $false }
            # scrcpy shortcuts: Alt+H = Home, Alt+B = Back
            Home      = @{ vk = 0x48; ctrl = $false; alt = $true }
            Back      = @{ vk = 0x42; ctrl = $false; alt = $true }
        }
        $k = $vkMap[$Key]
        if (-not $DryRun) {
            [CitRemoteUi]::SendVk([uint16]$k.vk, [bool]$k.ctrl, [bool]$k.alt)
        }
        [ordered]@{ action = 'key'; key = $Key; dry_run = [bool]$DryRun } | ConvertTo-Json -Compress
    }
}
