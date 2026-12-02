# 停止回声 Echo 后台服务（释放 8000 / 5173 端口）
$ports = @(8000, 5173)
foreach ($p in $ports) {
    $conns = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
        if ($c.OwningProcess -gt 4) {
            Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
            Write-Host "[Echo] 已停止端口 $p 上的进程 (PID $($c.OwningProcess))" -ForegroundColor Green
        }
    }
}
