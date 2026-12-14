# Makes runner\runner.env.local with a new random runner token (printed nowhere).
# The API server needs the same HANDOFF_RUNNER_TOKEN (the PC preview reads this file; on AWS it is a Secrets Manager value).
param([string]$Api = "http://127.0.0.1:8089", [string]$Python = "", [string]$CarlaExe = "C:\Users\omen\Downloads\CARLA_0.9.16\CarlaUE4.exe", [switch]$Force)
$EnvFile = Join-Path $PSScriptRoot "runner.env.local"
if ((Test-Path $EnvFile) -and -not $Force) { "runner.env.local가 이미 있어요 (-Force로 새로 만들기)"; return }
$bytes = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$token = ([Convert]::ToBase64String($bytes)).TrimEnd('=').Replace('+', '-').Replace('/', '_')
$lines = @("HANDOFF_API=$Api", "HANDOFF_RUNNER_TOKEN=$token", "RUNNER_NAME=사내 PC (GPU)", "RUNNER_GPU=RTX 5070 Laptop", "RUNNER_CARLA_PORT=2000", "RUNNER_CARLA_TOWN=Town04_Opt", "CARLA_EXE=$CarlaExe")
if ($Python) { $lines += "RUNNER_PYTHON=$Python" }
[IO.File]::WriteAllLines($EnvFile, $lines, (New-Object Text.UTF8Encoding $false))
"runner.env.local를 만들었어요 (토큰은 화면에 출력하지 않아요)"
