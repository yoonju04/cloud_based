# Windows: esmini v3.12.1(공식 GitHub 릴리스)이 없으면 한 번 받아서 컨트롤러를 돌려요.
#   powershell -ExecutionPolicy Bypass -File .\run_windows.ps1                       controller.py, 창 없이
#   powershell -ExecutionPolicy Bypass -File .\run_windows.ps1 -Window               esmini 창을 띄워서
#   powershell -ExecutionPolicy Bypass -File .\run_windows.ps1 -Code my_fix.py       다른 파일로
param([switch]$Window, [string]$Code = "controller.py", [ValidateSet("auto", "plain", "carla")][string]$Mode = "auto")
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$EsminiVersion = "v3.12.1"
$Lib = Join-Path $PSScriptRoot "esmini\bin\esminiLib.dll"
if ($env:ESMINI_LIB_PATH -and (Test-Path -LiteralPath $env:ESMINI_LIB_PATH)) {
    $Lib = $env:ESMINI_LIB_PATH
} elseif (-not (Test-Path -LiteralPath $Lib)) {
    $Url = "https://github.com/esmini/esmini/releases/download/$EsminiVersion/esmini-bin_Windows.zip"
    $Zip = Join-Path $PSScriptRoot "esmini.zip"
    Write-Host "esmini $EsminiVersion 받는 중 (한 번만): $Url"
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = "SilentlyContinue"
    Invoke-WebRequest -Uri $Url -OutFile $Zip -UseBasicParsing
    Expand-Archive -LiteralPath $Zip -DestinationPath $PSScriptRoot -Force
    Remove-Item -LiteralPath $Zip -Force
    if (-not (Test-Path -LiteralPath $Lib)) { throw "받은 압축에 esminiLib.dll이 없어요 ($Lib)." }
}
$Py = @()
if (Get-Command py -ErrorAction SilentlyContinue) { $Py = @("py", "-3") }
elseif (Get-Command python -ErrorAction SilentlyContinue) { $Py = @("python") }
else { throw "Python 3.9 이상이 필요해요: https://www.python.org/downloads/" }
$env:PYTHONUTF8 = "1"; $env:PYTHONIOENCODING = "utf-8"
$RunArgs = @($Py | Select-Object -Skip 1) + @("run_local.py", $Code, "--esmini", $Lib, "--mode", $Mode)
if ($Window) { $RunArgs += "--window" }
& $Py[0] @RunArgs
exit $LASTEXITCODE
