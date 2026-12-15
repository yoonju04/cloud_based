# Starts the esmini runner on the developer's PC in the background (no window).
# Settings: runner\esmini.env.local (not in git): HANDOFF_API, HANDOFF_RUNNER_TOKEN, ESMINI_LIB_PATH, RUNNER_NAME
#   .\runner\start_esmini_runner.ps1     start (or say it is already running)
#   .\runner\stop_esmini_runner.ps1      stop
$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot
$Repo = Split-Path $Here
$EnvFile = Join-Path $Here "esmini.env.local"
if (-not (Test-Path $EnvFile)) { throw "esmini.env.local가 없어요. runner\README.md의 '개발자 PC esmini 실행기'를 보고 만들어 주세요." }
$PidFile = Join-Path $Here "esmini_runner.pid"
if ((Test-Path $PidFile) -and (Get-Process -Id (Get-Content $PidFile) -ErrorAction SilentlyContinue)) { "esmini 실행기가 이미 돌고 있어요 (pid $(Get-Content $PidFile))"; return }
$Python = Join-Path $Repo "pipeline\.venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { $Python = "python" }
$Logs = Join-Path $Here "logs"; New-Item -ItemType Directory -Force $Logs | Out-Null
$env:PYTHONIOENCODING = "utf-8"
$p = Start-Process -FilePath $Python -ArgumentList @("-u", (Join-Path $Here "esmini_runner.py")) -WorkingDirectory $Repo -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $Logs "esmini_runner.log") -RedirectStandardError (Join-Path $Logs "esmini_runner.err.log")
$p.Id | Set-Content $PidFile
"esmini 실행기를 켰어요 (pid $($p.Id)). 로그: $Logs\esmini_runner.log"
