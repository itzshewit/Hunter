# Hunter Telegram bot — auto-restarting watchdog.
# Registered as a Windows Scheduled Task at user logon; runs hidden.
$ErrorActionPreference = 'Continue'
Set-Location 'D:\Hunter'
while ($true) {
    try {
        & python -m src.bot --loop 5 *>> 'D:\Hunter\bot.log'
    } catch {
        Add-Content 'D:\Hunter\bot.log' "$(Get-Date -Format o) bot exited: $_"
    }
    Start-Sleep -Seconds 10
}
