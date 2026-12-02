$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$WshShell = New-Object -ComObject WScript.Shell
$Desktop = ""
try {
    $reg = (Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders" -ErrorAction SilentlyContinue).Desktop
    if ($reg) { $Desktop = [Environment]::ExpandEnvironmentVariables($reg) }
} catch {}
if (-not $Desktop) { $Desktop = $WshShell.SpecialFolders("Desktop") }
if (-not $Desktop) { $Desktop = [Environment]::GetFolderPath("Desktop") }
if (-not $Desktop -and $env:USERPROFILE) { $Desktop = Join-Path $env:USERPROFILE "Desktop" }
$ShortcutPath = Join-Path $Desktop "Koma.lnk"
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "$Root\backend\.venv\Scripts\pythonw.exe"
$Shortcut.Arguments = "`"$Root\desktop_app.py`""
$Shortcut.WorkingDirectory = $Root
$Shortcut.Description = "Koma — Video & Article Language Chunk Workbench"
if (Test-Path "$Root\koma.ico") {
    $Shortcut.IconLocation = "$Root\koma.ico"
} elseif (Test-Path "$Root\echo.ico") {
    $Shortcut.IconLocation = "$Root\echo.ico"
}
$Shortcut.Save()
Write-Host "[Koma] 已成功在桌面生成快捷方式：$ShortcutPath" -ForegroundColor Green
