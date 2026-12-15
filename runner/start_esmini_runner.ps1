# Starts the esmini runner on the developer's PC in the background (no window).
# First time: runner\setup_esmini_runner.ps1 (asks for the settings and makes it start at sign-in).
# Settings: runner\esmini.env.local (not in git): HANDOFF_API, HANDOFF_RUNNER_TOKEN, ESMINI_LIB_PATH, RUNNER_NAME
#   .\runner\start_esmini_runner.ps1     start (or say it is already running)
#   .\runner\stop_esmini_runner.ps1      stop
$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot
$Repo = Split-Path $Here
$EnvFile = Join-Path $Here "esmini.env.local"
if (-not (Test-Path $EnvFile)) { throw "esmini.env.local가 없어요. runner\setup_esmini_runner.ps1을 먼저 실행해 주세요." }
$PidFile = Join-Path $Here "esmini_runner.pid"
# After a reboot another program can have the old pid, so look at what is running, not only at the number.
$Running = if (Test-Path $PidFile) { Get-CimInstance Win32_Process -Filter "ProcessId = $(Get-Content $PidFile)" | Where-Object { $_.CommandLine -like "*esmini_runner.py*" } }
if ($Running) { "esmini 실행기가 이미 돌고 있어요 (pid $(Get-Content $PidFile))"; return }
$Python = Join-Path $Repo "pipeline\.venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { $Python = "python" }
$Logs = Join-Path $Here "logs"; New-Item -ItemType Directory -Force $Logs | Out-Null
$env:PYTHONIOENCODING = "utf-8"
$p = Start-Process -FilePath $Python -ArgumentList @("-u", (Join-Path $Here "esmini_runner.py")) -WorkingDirectory $Repo -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $Logs "esmini_runner.log") -RedirectStandardError (Join-Path $Logs "esmini_runner.err.log")
$p.Id | Set-Content $PidFile
"esmini 실행기를 켰어요 (pid $($p.Id)). 로그: $Logs\esmini_runner.log"
