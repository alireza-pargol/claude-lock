@echo off
rem Double-click me: installs or updates Claude Lock for this Windows user (see install.ps1).
setlocal
set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
"%PS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set CODE=%ERRORLEVEL%
rem Started from Explorer, the window would close before anyone could read it.
"%PS%" -NoProfile -Command "$q='ProcessId='; $p=(Get-CimInstance Win32_Process -Filter ($q+$PID)).ParentProcessId; $g=(Get-CimInstance Win32_Process -Filter ($q+$p)).ParentProcessId; exit [int]((Get-Process -Id $g -ErrorAction SilentlyContinue).Name -ne 'explorer')" && pause
exit /b %CODE%
