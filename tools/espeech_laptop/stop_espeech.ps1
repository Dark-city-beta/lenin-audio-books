# Остановка озвучки ESpeech для Lenin Audio Books: кнопка «Отключить» в вебе (Freeman заходит по SSH под darkc)
# или вручную. Гасит по командной строке, по порядку: окно запуска с туннелем (иначе оно поднимет туннель снова),
# циклы перезапуска (иначе они поднимут серверы), серверы ESpeech, RVC и Qwen, сам туннель ssh.
# Чужие процессы (запущенные другим пользователем Windows) без прав администратора не гасятся: скрипт их называет.

$steps = @(
    @{ what = 'окно запуска и туннеля'; match = { $_.Name -match '^powershell' -and $_.CommandLine -match 'start_espeech\.ps1' } },
    @{ what = 'циклы перезапуска';      match = { $_.Name -eq 'cmd.exe' -and $_.CommandLine -match 'server_loop\.cmd|rvc_loop\.cmd|qwen_loop\.cmd|start_espeech\.cmd' } },
    @{ what = 'серверы ESpeech, RVC, Qwen'; match = { $_.Name -eq 'python.exe' -and $_.CommandLine -match 'espeech_server\.py|rvc_server\.py|qwen_server\.py' } },
    @{ what = 'туннель на Freeman';     match = { $_.Name -eq 'ssh.exe' -and $_.CommandLine -match '-R\s+"?127\.0\.0\.1:879\d:127\.0\.0\.1:8792' } }
)
$failed = 0
foreach ($s in $steps) {
    $procs = @(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine } | Where-Object $s.match)
    foreach ($p in $procs) {
        try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop }
        catch { if (Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue) { $failed++; Write-Output "не удалось остановить $($s.what): процесс $($p.ProcessId)" } }
    }
    Write-Output "$($s.what): остановлено $($procs.Count)"
    Start-Sleep -Milliseconds 300
}
if ($failed) { Write-Output "ОСТАЛИСЬ ПРОЦЕССЫ: $failed"; exit 1 }
Write-Output 'Озвучка на ноутбуке остановлена'
