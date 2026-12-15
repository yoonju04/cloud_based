$PidFile = Join-Path $PSScriptRoot "esmini_runner.pid"
if (Test-Path $PidFile) { Stop-Process -Id (Get-Content $PidFile) -ErrorAction SilentlyContinue; Remove-Item $PidFile; "esmini 실행기를 껐어요" } else { "켜진 esmini 실행기가 없어요" }
