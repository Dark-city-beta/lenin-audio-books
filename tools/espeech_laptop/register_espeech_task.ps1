# Задача планировщика Windows «Lenin ESpeech»: запускает озвучку ESpeech (start_espeech.ps1, без окна)
# при входе пользователя в Windows и по команде «schtasks /run» (кнопка «Подключить» в вебе Lenin Audio Books,
# Freeman заходит на ноутбук по SSH). Запускать от того пользователя, под которым работает Windows на ноутбуке:
#   powershell -NoProfile -ExecutionPolicy Bypass -File D:\tts_lab\scripts\register_espeech_task.ps1
# Повторный запуск пересоздаёт задачу. Удалить: Unregister-ScheduledTask -TaskName 'Lenin ESpeech' -Confirm:$false

$name = 'Lenin ESpeech'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name  # КОМПЬЮТЕР\пользователь (в SSH $env:USERDOMAIN = WORKGROUP)
# Всё, что пишет start_espeech.ps1, уходит в журнал: окна нет
$cmd = "& 'D:\tts_lab\start_espeech.ps1' *> 'D:\tts_lab\logs\start_espeech.log'"
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command `"$cmd`"" -WorkingDirectory 'D:\tts_lab'
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$trigger.Delay = 'PT30S'  # после входа дать Windows и сети подняться
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
# Без ограничения времени (по умолчанию Windows гасит задачу через 3 дня), второй экземпляр не запускать
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
    -Description 'Озвучка ESpeech для Lenin Audio Books: сервер на видеокарте, сервер RVC и туннель на Freeman' -Force |
    Select-Object TaskName, State | Format-List
