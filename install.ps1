# Install (or update) Claude Lock for this Windows user: desktop app, terminal UI, CLI and watchdog.
#   .\install.cmd               install or update (or double-click it)
#   .\install.cmd -Uninstall    remove the app (run 'claude-lock off' first to undo the lock itself)
# Needs no administrator rights. Windows asks for them later, when an action really needs them.
param([switch]$Uninstall)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$Src = $PSScriptRoot
$AppId = 'io.github.alirezapargol.ClaudeLock'
$Venv = if ($env:CLAUDE_LOCK_VENV) { $env:CLAUDE_LOCK_VENV } else { "$env:USERPROFILE\.local\share\claude-lock\venv" }
$Bin = "$env:USERPROFILE\.local\bin"
$Menu = if ($env:CLAUDE_LOCK_MENU) { $env:CLAUDE_LOCK_MENU } else { [Environment]::GetFolderPath('Programs') }
$Shortcut = "$Menu\Claude Lock.lnk"
$Reg = "HKCU:\Software\Classes\AppUserModelId\$AppId"
$Py = "$Venv\Scripts\python.exe"

function Say($t) { Write-Host '> ' -ForegroundColor DarkYellow -NoNewline; Write-Host $t }
function Die($t) { Write-Host "x $t" -ForegroundColor Red; exit 1 }
function Invoke-Checked($what) { if ($LASTEXITCODE) { Die "$what failed (exit code $LASTEXITCODE)" } }

# A running .exe cannot be overwritten, but it can be renamed. The old one goes at the next install.
function Move-Aside($f) {
  Get-ChildItem "$f.old*" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
  if (Test-Path -LiteralPath $f) {
    $old = "$f.old" + (Get-Date -Format 'yyyyMMddHHmmss')
    Move-Item -LiteralPath $f $old
    return $old
  }
}

if ($Uninstall) {
  if (Test-Path -LiteralPath $Py) {
    & $Py -I -m claudelock.winsvc --uninstall
    if ($LASTEXITCODE) { exit 1 }
  }
  foreach ($f in $Shortcut, "$Bin\claude-lock-sync.cmd") { if (Test-Path -LiteralPath $f) { Remove-Item -LiteralPath $f -Force } }
  $null = Move-Aside "$Bin\claude-lock.exe"
  Get-ChildItem "$Bin\claude-lock.exe.old*" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
  if (Test-Path $Reg) { Remove-Item $Reg -Recurse -Force }
  if (Test-Path -LiteralPath "$Venv\pyvenv.cfg") {
    # a program that just ended, or a virus scanner, holds its files a moment longer
    for ($i = 1; Test-Path -LiteralPath $Venv; $i++) {
      try { Remove-Item -LiteralPath $Venv -Recurse -Force } catch {
        if ($i -ge 10) { Die "close the Claude Lock window first, then run this again ($Venv is in use)" }
        Start-Sleep -Seconds 1
      }
    }
  }
  Say "removed (settings kept in ~\.config\claude-lock, history in ~\.local\state\claude-lock)"
  exit 0
}

# ---------- Python ----------
$Test = 'import struct, sys; sys.exit(0 if sys.version_info >= (3, 11) and struct.calcsize(''P'') == 8 else 1)'
$Uv = Get-Command uv -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not (Test-Path -LiteralPath $Py) -or -not (Test-Path -LiteralPath "$Venv\pyvenv.cfg")) {
  $Base = $null
  $try = @()
  if ($env:CLAUDE_LOCK_PYTHON) { $try += , @($env:CLAUDE_LOCK_PYTHON) }
  if (Get-Command py -ErrorAction SilentlyContinue) { $try += , @('py', '-3') }
  # WindowsApps\python.exe is only a pointer to the Store when no Python is installed
  foreach ($c in Get-Command python, python3 -All -ErrorAction SilentlyContinue) { $try += , @($c.Source) }
  foreach ($t in $try) {
    $rest = @($t | Select-Object -Skip 1)
    try {
      $ErrorActionPreference = 'Continue'
      & $t[0] @rest -c $Test 2>$null | Out-Null
      if ($LASTEXITCODE -eq 0) { $Base = (& $t[0] @rest -c 'import sys; print(sys.executable)' | Select-Object -Last 1); break }
    } catch { } finally { $ErrorActionPreference = 'Stop' }
  }
  if (-not $Base -and -not $Uv) { Die 'Python 3.11 or newer (64-bit) is needed. Install it with: winget install Python.Python.3.13   then open a new window and run this again.' }
  Say "Python environment: $Venv"
  $null = New-Item -ItemType Directory -Force (Split-Path $Venv)
  if ($Uv) { & $Uv.Source venv -q --python $(if ($Base) { $Base } else { '3.13' }) $Venv } else { & $Base -m venv $Venv }
  Invoke-Checked 'creating the Python environment'
} else {
  & $Py -c $Test
  if ($LASTEXITCODE) { Die "the Python behind $Venv is gone or too old: delete that folder and run this again" }
}

$Exe = "$Venv\Scripts\claude-lock.exe"
Say $(if (Test-Path -LiteralPath $Exe) { 'app and libraries' } else { 'app and libraries (this downloads about 100 MB once)' })
$old = Move-Aside $Exe
if ($Uv) { & $Uv.Source pip install -q --python $Py -e $Src } else { & $Py -m pip install -q --disable-pip-version-check -e $Src }
if ($LASTEXITCODE -or -not (Test-Path -LiteralPath $Exe)) {
  if ($old) { Move-Item -LiteralPath $old $Exe -Force }
  Die 'installing the libraries failed (see above). Behind a filter? Set HTTPS_PROXY to your proxy, e.g. http://127.0.0.1:2080, and run this again.'
}

# ---------- commands, Start menu, notifications ----------
$null = New-Item -ItemType Directory -Force $Bin, $Menu
$null = Move-Aside "$Bin\claude-lock.exe"
Copy-Item -LiteralPath $Exe "$Bin\claude-lock.exe"
Set-Content -LiteralPath "$Bin\claude-lock-sync.cmd" -Encoding Ascii -Value "@rem Claude Lock app: same as 'claude-lock sync'.`r`n@`"%~dp0claude-lock.exe`" sync %*"

Say 'Start menu entry'
$l = (New-Object -ComObject WScript.Shell).CreateShortcut($Shortcut)
$l.TargetPath = "$Venv\Scripts\pythonw.exe"
$l.Arguments = '-I -m claudelock.gui_win'
$l.WorkingDirectory = $env:USERPROFILE
$l.IconLocation = "$Src\claudelock\claude-lock.ico"
$l.Description = 'Pin Claude to one proxy route'
$l.Save()
& $Py -I -m claudelock.winsvc --shortcut $Shortcut      # so the taskbar and notifications know the app
if ($LASTEXITCODE) { Say 'the shortcut works, but pinning the open window to the taskbar will not' }
$null = New-Item -Path $Reg -Force
$null = New-ItemProperty -Path $Reg -Name DisplayName -Value 'Claude Lock' -Force
$null = New-ItemProperty -Path $Reg -Name IconUri -Value "$Src\claudelock\claude-lock.ico" -Force

# Point running services at the new code. The watchdog restarts only while the proxy is live:
# a restart against a dead proxy would freeze every Claude session within seconds.
& $Py -I -m claudelock.winsvc --updated
Invoke-Checked 'updating the background services'

$onPath = ($env:PATH -split ';' | ForEach-Object { $_.TrimEnd('\') }) -contains $Bin
if (-not $onPath) {
  Say "for the 'claude-lock' command, run this once in PowerShell and open a new window:"
  Write-Host "    [Environment]::SetEnvironmentVariable('Path', [Environment]::GetEnvironmentVariable('Path','User') + ';$Bin', 'User')"
}
Say "done. Open 'Claude Lock' from the Start menu, or run: claude-lock (window), claude-lock tui, claude-lock status"
