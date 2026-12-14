# Starts the CARLA runner in the background (no window). Settings: runner\runner.env.local (not in git).
#   .\runner\start_runner.ps1            start (or say it is already running)
#   .\runner\stop_runner.ps1             stop
$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot
$EnvFile = Join-Path $Here "runner.env.local"
if (-not (Test-Path $EnvFile)) { throw "runner.env.local가 없어요. 먼저 .\runner\new_token.ps1 을 실행하세요." }
$Settings = @{}
Get-Content $EnvFile -Encoding UTF8 | Where-Object { $_ -match '^\s*[A-Za-z_][A-Za-z0-9_]*\s*=' } | ForEach-Object { $k, $v = $_ -split '=', 2; $Settings[$k.Trim()] = $v.Trim().Trim('"') }
$PidFile = Join-Path $Here "runner.pid"
if ((Test-Path $PidFile) -and (Get-Process -Id (Get-Content $PidFile) -ErrorAction SilentlyContinue)) { "CARLA 실행기가 이미 돌고 있어요 (pid $(Get-Content $PidFile))"; return }
$Python = if ($Settings.RUNNER_PYTHON) { $Settings.RUNNER_PYTHON } else { "py" }
$Logs = Join-Path $Here "logs"; New-Item -ItemType Directory -Force $Logs | Out-Null
# Only this process gets the CARLA settings; the user's own CARLA_PORT variable is left alone.
$env:RUNNER_CARLA_PORT = if ($Settings.RUNNER_CARLA_PORT) { $Settings.RUNNER_CARLA_PORT } else { "2000" }
$env:RUNNER_CARLA_TOWN = if ($Settings.RUNNER_CARLA_TOWN) { $Settings.RUNNER_CARLA_TOWN } else { "Town04_Opt" }
$env:PYTHONIOENCODING = "utf-8"
$RunArgs = @("-u", (Join-Path $Here "carla_runner.py"))
if ($Python -eq "py") { $RunArgs = @("-3.12") + $RunArgs }
$p = Start-Process -FilePath $Python -ArgumentList $RunArgs -WorkingDirectory (Split-Path $Here) -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $Logs "runner.log") -RedirectStandardError (Join-Path $Logs "runner.err.log")
$p.Id | Set-Content $PidFile
"CARLA 실행기를 켰어요 (pid $($p.Id)). 로그: $Logs\runner.log"
