$PidFile = Join-Path $PSScriptRoot "esmini_runner.pid"
if (Test-Path $PidFile) { Get-CimInstance Win32_Process -Filter "ProcessId = $(Get-Content $PidFile)" | Where-Object { $_.CommandLine -like "*esmini_runner.py*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }; Remove-Item $PidFile; "esmini 실행기를 껐어요" } else { "켜진 esmini 실행기가 없어요" }
