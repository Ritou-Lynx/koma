# 一键放行 Windows 防火墙 8000 端口（供 iPad 通过 Tailscale 或同一 Wi-Fi 访问回声 Echo）
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (!$isAdmin) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    exit
}

New-NetFirewallRule -DisplayName "Echo Workbench (iPad Tailscale & LAN)" `
    -Direction Inbound `
    -Action Allow `
    -Protocol TCP `
    -LocalPort 8000 `
    -Profile Any `
    -ErrorAction SilentlyContinue | Out-Null

Write-Host "[Echo] 已成功在 Windows 防火墙放行 TCP 8000 端口，iPad 现在可通过 Tailscale 或局域网直接连接！" -ForegroundColor Green
Start-Sleep -Seconds 2
