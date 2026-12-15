# Windows: downloads esmini v3.12.1 (official GitHub release) if missing, then runs this case.
#   powershell -ExecutionPolicy Bypass -File .\run_windows.ps1             headless, local + SIL
#   powershell -ExecutionPolicy Bypass -File .\run_windows.ps1 -Window     with the esmini window
#   powershell -ExecutionPolicy Bypass -File .\run_windows.ps1 -Level sil  SIL only
param(
    [switch]$Window,
    [ValidateSet("both", "sil", "local")]
    [string]$Level = "both"
)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$EsminiVersion = "v3.12.1"
$Lib = Join-Path $PSScriptRoot "esmini\bin\esminiLib.dll"

if ($env:ESMINI_LIB_PATH -and (Test-Path -LiteralPath $env:ESMINI_LIB_PATH)) {
    $Lib = $env:ESMINI_LIB_PATH
    Write-Host "Using esmini from ESMINI_LIB_PATH: $Lib"
} elseif (-not (Test-Path -LiteralPath $Lib)) {
    $Url = "https://github.com/esmini/esmini/releases/download/$EsminiVersion/esmini-bin_Windows.zip"
    $Zip = Join-Path $PSScriptRoot "esmini.zip"
    Write-Host "Downloading esmini $EsminiVersion (once): $Url"
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = "SilentlyContinue"
    Invoke-WebRequest -Uri $Url -OutFile $Zip -UseBasicParsing
    Expand-Archive -LiteralPath $Zip -DestinationPath $PSScriptRoot -Force
    Remove-Item -LiteralPath $Zip -Force
    if (-not (Test-Path -LiteralPath $Lib)) { throw "esminiLib.dll is not in the downloaded archive ($Lib)." }
}

$Py = @()
if (Get-Command py -ErrorAction SilentlyContinue) { $Py = @("py", "-3") }
elseif (Get-Command python -ErrorAction SilentlyContinue) { $Py = @("python") }
else { throw "Python 3.9+ was not found. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH')." }
$Exe = $Py[0]
$Pre = @($Py | Select-Object -Skip 1)

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$Req = @(Get-Content -LiteralPath (Join-Path $PSScriptRoot "requirements.txt") | Where-Object { $_.Trim() -and -not $_.Trim().StartsWith("#") })
if ($Req.Count -gt 0) { & $Exe @Pre -m pip install -q -r requirements.txt }

$RunArgs = $Pre + @("run_case.py", "--esmini", $Lib, "--level", $Level)
if ($Window) { $RunArgs += "--window" }
& $Exe @RunArgs
exit $LASTEXITCODE
