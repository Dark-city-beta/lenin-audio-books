# Озвучка ESpeech для Lenin Audio Books: сервер на видеокарте ноутбука и туннель на Freeman.
# Запуск: двойной щелчок по start_espeech.cmd. Окно можно свернуть; пока оно открыто, Freeman может озвучивать.
# Сервер слушает только 127.0.0.1:8792. Туннель открывает сам ноутбук, поэтому брандмауэр и права администратора не нужны.

$env:HF_HOME = 'D:\tts_lab\hf'
$env:HF_HUB_OFFLINE = '1'
$env:PYTHONIOENCODING = 'utf-8'
$py = 'D:\tts_lab\venv_f5\Scripts\python.exe'
$logs = 'D:\tts_lab\logs'
New-Item -ItemType Directory -Force $logs | Out-Null
$Host.UI.RawUI.WindowTitle = 'ESpeech для Lenin Audio Books'

function Test-Server {
    try { return (Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 'http://127.0.0.1:8792/health').StatusCode -eq 200 }
    catch { return $false }
}

$srv = $null
if (Test-Server) {
    Write-Host 'Сервер ESpeech уже работает.'
} else {
    Write-Host 'Запускаю сервер ESpeech (модели грузятся около 20 секунд)...'
    $srv = Start-Process -FilePath $py -ArgumentList '"D:\tts_lab\scripts\espeech_server.py"' -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput "$logs\server_out.log" -RedirectStandardError "$logs\server_err.log"
    for ($i = 0; $i -lt 60 -and -not (Test-Server); $i++) {
        if ($srv.HasExited) { Write-Host "Сервер не запустился, смотрите $logs\server_err.log"; Read-Host 'Enter, чтобы закрыть'; exit 1 }
        Start-Sleep -Seconds 2
    }
    Write-Host 'Сервер готов.'
}

# Туннель: первый свободный порт на Freeman из 8792, 8793, 8794 (старый туннель после обрыва может держать порт).
$ports = 8792, 8793, 8794
Write-Host 'Подключаю туннель на Freeman. При обрыве переподключается сам. Закройте окно, чтобы остановить.'
try {
    while ($true) {
        foreach ($p in $ports) {
            $t = Get-Date
            Write-Host "$(Get-Date -Format HH:mm:ss) туннель на порт $p..."
            ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ConnectTimeout=15 `
                -R "127.0.0.1:${p}:127.0.0.1:8792" freeman
            if (((Get-Date) - $t).TotalSeconds -gt 60) { break }  # туннель работал и оборвался: снова с первого порта
        }
        Write-Host "$(Get-Date -Format HH:mm:ss) нет связи с Freeman, повтор через 10 с..."
        Start-Sleep -Seconds 10
    }
} finally {
    if ($srv -and -not $srv.HasExited) { Stop-Process -Id $srv.Id -Force }
}
