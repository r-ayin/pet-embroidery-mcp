param([string]$File, [string]$Shot, [int]$Wait = 22)
$exe = 'E:\PE-DESIGN-CN\program files\Brother\PE-DESIGN NEXT\Embedit.exe'
Get-Process Embedit -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 3
Start-Process -FilePath $exe -ArgumentList ('"' + $File + '"')
Start-Sleep -Seconds $Wait
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class PW {
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr l);
  public delegate bool EnumWindowsProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, System.Text.StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint flags);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
}
"@
$target = [IntPtr]::Zero
$title = ""
$cb = [PW+EnumWindowsProc]{
  param($h, $l)
  if ([PW]::IsWindowVisible($h)) {
    $sb = New-Object System.Text.StringBuilder 512
    [void][PW]::GetWindowText($h, $sb, 512)
    if ($sb.ToString() -like '*.pes - Layout & Editing') {
      $script:target = $h
      $script:title = $sb.ToString()
      return $false
    }
  }
  return $true
}
[void][PW]::EnumWindows($cb, [IntPtr]::Zero)
if ($target -eq [IntPtr]::Zero) { Write-Output "NO_WINDOW"; exit 1 }
$r = New-Object PW+RECT
[void][PW]::GetWindowRect($target, [ref]$r)
$w = $r.Right - $r.Left; $h2 = $r.Bottom - $r.Top
$bmp = New-Object System.Drawing.Bitmap $w, $h2
$g = [System.Drawing.Graphics]::FromImage($bmp)
$hdc = $g.GetHdc()
[void][PW]::PrintWindow($target, $hdc, 2)
$g.ReleaseHdc($hdc); $g.Dispose()
$bmp.Save($Shot, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()
Write-Output ("captured: " + $title + " -> " + $Shot + " " + $w + "x" + $h2)
