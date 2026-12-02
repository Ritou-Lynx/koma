# Echo 视频外语精读工作台 — 单端口生产级启动脚本（无终端驻留，同时服务桌面端与 iPad Tailscale）
param(
    [switch]$Dev,
    [switch]$NoWindow
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = "$Root\backend\.venv\Scripts\python.exe"
$DistIndex = "$Root\frontend\dist\index.html"
$LogOut = "$Root\backend\.data\server.log"
$LogErr = "$Root\backend\.data\server.err.log"

New-Item -ItemType Directory -Force -Path "$Root\backend\.data" | Out-Null

function Test-PortListening([int]$Port) {
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $tcp.Connect("127.0.0.1", $Port)
        $tcp.Close()
        return $true
    } catch {
        return $false
    }
}

function Open-EchoWindow([string]$TargetUrl) {
    if ($NoWindow) { return }
    $pyw = "$Root\backend\.venv\Scripts\pythonw.exe"
    if ((Test-Path $pyw) -and (Test-Path "$Root\desktop_app.py")) {
        Start-Process -FilePath $pyw -ArgumentList "`"$Root\desktop_app.py`"" -WorkingDirectory $Root
        return
    }
    $edge = "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe"
    if (!(Test-Path $edge)) { $edge = "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe" }
    if (Test-Path $edge) {
        Start-Process -FilePath $edge -ArgumentList "--app=$TargetUrl"
    } else {
        Start-Process $TargetUrl
    }
}

# Build static frontend once if dist does not exist yet
if (!$Dev -and !(Test-Path $DistIndex)) {
    Push-Location "$Root\frontend"
    npm run build
    Pop-Location
}

if (!(Test-PortListening 8000)) {
    $uvicornArgs = @("-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000")
    if ($Dev) { $uvicornArgs += "--reload" }
    Start-Process -FilePath $PythonExe `
        -ArgumentList $uvicornArgs `
        -WorkingDirectory "$Root\backend" `
        -WindowStyle Hidden `
        -RedirectStandardOutput $LogOut `
        -RedirectStandardError $LogErr

    for ($i = 0; $i -lt 35; $i++) {
        Start-Sleep -Milliseconds 250
        if (Test-PortListening 8000) { break }
    }
}

if ($Dev) {
    if (!(Test-PortListening 5173)) {
        Start-Process -FilePath "cmd.exe" `
            -ArgumentList "/c", "npm run dev" `
            -WorkingDirectory "$Root\frontend" `
            -WindowStyle Minimized
        for ($i = 0; $i -lt 35; $i++) {
            Start-Sleep -Milliseconds 300
            if (Test-PortListening 5173) { break }
        }
    }
    Open-EchoWindow "http://localhost:5173"
} else {
    Open-EchoWindow "http://127.0.0.1:8000"
}
