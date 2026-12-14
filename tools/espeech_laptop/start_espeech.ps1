# Озвучка ESpeech для Lenin Audio Books: сервер на видеокарте ноутбука и туннель на Freeman.
# Запуск: сам при входе в Windows и по кнопке «Подключить» в вебе (задача планировщика «Lenin ESpeech»,
# scripts\register_espeech_task.ps1; окна нет, вывод в logs\start_espeech.log). Остановка: кнопка «Отключить»
# или stop_espeech.ps1. Вручную: двойной щелчок по start_espeech.cmd; пока окно открыто, Freeman может озвучивать.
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
    # server_loop.cmd поднимает сервер снова, если он упал или его перезапустили
    $srv = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', '"D:\tts_lab\scripts\server_loop.cmd"' -WindowStyle Hidden -PassThru
    for ($i = 0; $i -lt 90 -and -not (Test-Server); $i++) { Start-Sleep -Seconds 2 }
    if (Test-Server) { Write-Host 'Сервер готов.' } else { Write-Host "Сервер пока не отвечает, смотрите $logs\server_err.log" }
}

# Сервер RVC: голоса с моделью (орк друга) сервер ESpeech после синтеза отдаёт ему на перекраску
function Test-Rvc {
    try { return (Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 'http://127.0.0.1:8795/health').StatusCode -eq 200 }
    catch { return $false }
}
$rvc = $null
if (Test-Rvc) {
    Write-Host 'Сервер RVC уже работает.'
} else {
    Write-Host 'Запускаю сервер RVC (для голосов с моделью, например орка)...'
    $rvc = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', '"D:\tts_lab\scripts\rvc_loop.cmd"' -WindowStyle Hidden -PassThru
}

# Сервер Qwen с ударениями: голоса типажей WH40k (космодесантник, комиссар и т. д.); ему реплики пересылает сервер
# ESpeech. Не отвечает: эти реплики читает ESpeech-клон того же образца, книга не встаёт.
function Test-Qwen {
    try { return (Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 'http://127.0.0.1:8796/health').StatusCode -eq 200 }
    catch { return $false }
}
$qwen = $null
if (Test-Qwen) {
    Write-Host 'Сервер Qwen уже работает.'
} else {
    Write-Host 'Запускаю сервер Qwen (голоса типажей, модель грузится около минуты)...'
    $qwen = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', '"D:\tts_lab\scripts\qwen_loop.cmd"' -WindowStyle Hidden -PassThru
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
    if ($srv -and -not $srv.HasExited) { taskkill /T /F /PID $srv.Id | Out-Null }
    if ($rvc -and -not $rvc.HasExited) { taskkill /T /F /PID $rvc.Id | Out-Null }
    if ($qwen -and -not $qwen.HasExited) { taskkill /T /F /PID $qwen.Id | Out-Null }
}
