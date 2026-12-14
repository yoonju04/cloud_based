# Stops the CARLA runner started by start_runner.ps1 (CARLA itself keeps running).
$PidFile = Join-Path $PSScriptRoot "runner.pid"
if (Test-Path $PidFile) { Stop-Process -Id (Get-Content $PidFile) -Force -ErrorAction SilentlyContinue; Remove-Item $PidFile; "CARLA 실행기를 껐어요" } else { "켜진 실행기가 없어요" }
