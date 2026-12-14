param(
    [Parameter(Mandatory=$true)][string]$File,
    [Parameter(Mandatory=$true)][string]$Shot,
    [int]$Wait = 20,
    [switch]$KeepOpen
)

$ErrorActionPreference = "Stop"
$exe = 'E:\PE-DESIGN-CN\program files\Brother\PE-DESIGN NEXT\Embedit.exe'
$fileName = [System.IO.Path]::GetFileName($File)

function Kill-AllEmbedit {
    for ($attempt = 0; $attempt -lt 5; $attempt++) {
        $procs = Get-Process Embedit -ErrorAction SilentlyContinue
        if (-not $procs) { return 0 }
        & taskkill.exe /F /IM Embedit.exe 2>$null | Out-Null
        Start-Sleep -Milliseconds 800
    }
    return (Get-Process Embedit -ErrorAction SilentlyContinue).Count
}

# 1. Guarantee zero stale Embedit instances before starting
$left = Kill-AllEmbedit
if ($left -ne 0) {
    Write-Output "ERROR: stale_embedit_count=$left after taskkill"
    exit 2
}

Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public class PeWin {
    public delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr parent, EnumProc cb, IntPtr l);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassNameW(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint flags);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }

    public static string TextOf(IntPtr h) {
        var sb = new StringBuilder(512);
        GetWindowTextW(h, sb, 512);
        return sb.ToString();
    }
    public static string ClassOf(IntPtr h) {
        var sb = new StringBuilder(128);
        GetClassNameW(h, sb, 128);
        return sb.ToString();
    }
    public static List<IntPtr> TopWindowsForPid(uint targetPid) {
        var list = new List<IntPtr>();
        EnumWindows((h, l) => {
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            if (pid == targetPid && IsWindowVisible(h)) list.Add(h);
            return true;
        }, IntPtr.Zero);
        return list;
    }
    public static List<string> ChildSummary(IntPtr parent) {
        var list = new List<string>();
        EnumChildWindows(parent, (h, l) => {
            string cls = ClassOf(h);
            string txt = TextOf(h);
            list.Add(cls + "|" + txt);
            return true;
        }, IntPtr.Zero);
        return list;
    }
}
"@

# 2. Launch a single tracked PID
$proc = Start-Process -FilePath $exe -ArgumentList ('"' + $File + '"') -PassThru
$targetPid = [uint32]$proc.Id

$mainHwnd = [IntPtr]::Zero
$mainTitle = ""
$errorDialogs = @()
$deadline = (Get-Date).AddSeconds($Wait)

while ((Get-Date) -lt $deadline) {
    if ($proc.HasExited) { break }
    $wins = [PeWin]::TopWindowsForPid($targetPid)
    foreach ($h in $wins) {
        $t = [PeWin]::TextOf($h)
        $c = [PeWin]::ClassOf($h)
        if ($c -eq "#32770" -and ($t -match "Error|错误|异常|失败|PE-DESIGN|Layout")) {
            $childTexts = ([PeWin]::ChildSummary($h) | Where-Object { $_ -like "Static|*" }) -join " ; "
            if ($childTexts -match "Error|错误|异常|失败|无法|unexpected|runtime") {
                $errorDialogs += "$t :: $childTexts"
            }
        }
        if ($t -like "*$fileName*Layout & Editing*") {
            $mainHwnd = $h
            $mainTitle = $t
        }
    }
    if ($errorDialogs.Count -gt 0) { break }
    if ($mainHwnd -ne [IntPtr]::Zero) {
        # Give PE-DESIGN a moment to finish computing stitches and painting the canvas
        Start-Sleep -Seconds 3
        break
    }
    Start-Sleep -Milliseconds 500
}

if ($errorDialogs.Count -gt 0) {
    Write-Output ("ERROR_DIALOG: " + ($errorDialogs -join " || "))
    if (-not $KeepOpen) { [void](Kill-AllEmbedit) }
    exit 3
}
if ($mainHwnd -eq [IntPtr]::Zero) {
    $allTitles = ([PeWin]::TopWindowsForPid($targetPid) | ForEach-Object { [PeWin]::TextOf($_) }) -join " ; "
    Write-Output "NO_MATCHING_WINDOW pid=$targetPid expected=$fileName seen=[$allTitles]"
    if (-not $KeepOpen) { [void](Kill-AllEmbedit) }
    exit 1
}

# 3. Inspect exact Win32 child controls (stitch simulator /NNNNN & sewing order items)
$children = [PeWin]::ChildSummary($mainHwnd)
$simMax = -1
$subWndCount = 0
foreach ($line in $children) {
    if ($line -match '^Static\|/(\d+)$') {
        $v = [int]$Matches[1]
        if ($v -gt $simMax) { $simMax = $v }
    }
    if ($line -like 'SubWnd|*') {
        $subWndCount++
    }
}
$simTotal = if ($simMax -ge 0) { "$simMax" } else { "" }

# 4. Capture ONLY this PID's main window
$r = New-Object PeWin+RECT
[void][PeWin]::GetWindowRect($mainHwnd, [ref]$r)
$w = [Math]::Max(1, $r.Right - $r.Left)
$h2 = [Math]::Max(1, $r.Bottom - $r.Top)
$shotDir = Split-Path -Parent $Shot
if ($shotDir -and -not (Test-Path $shotDir)) { New-Item -ItemType Directory -Path $shotDir -Force | Out-Null }
$bmp = New-Object System.Drawing.Bitmap $w, $h2
$g = [System.Drawing.Graphics]::FromImage($bmp)
$hdc = $g.GetHdc()
[void][PeWin]::PrintWindow($mainHwnd, $hdc, 2)
$g.ReleaseHdc($hdc); $g.Dispose()
$bmp.Save($Shot, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()

$sha = (Get-FileHash -Algorithm SHA256 -Path $Shot).Hash.ToLower()

# 5. Clean up so zero stale processes remain
if (-not $KeepOpen) {
    $after = Kill-AllEmbedit
} else {
    $after = (Get-Process Embedit -ErrorAction SilentlyContinue).Count
}

Write-Output "PID=$targetPid"
Write-Output "TITLE=$mainTitle"
Write-Output "SIM_STITCHES=$simTotal"
Write-Output "SUBWND_COUNT=$subWndCount"
Write-Output "SHOT=$Shot"
Write-Output "SIZE=${w}x${h2}"
Write-Output "SHA256=$sha"
Write-Output "REMAINING_PROC=$after"
