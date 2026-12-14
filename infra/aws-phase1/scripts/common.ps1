# Shared settings for the PowerShell scripts. Dot-source it:  . "$PSScriptRoot\common.ps1"
# Override with environment variables, e.g.  $env:AWS_REGION = "ap-northeast-2"
$ErrorActionPreference = "Stop"
$ScriptsDir = $PSScriptRoot
$RepoRoot = (Resolve-Path (Join-Path $ScriptsDir "..\..\..")).Path
$TfDir = (Resolve-Path (Join-Path $ScriptsDir "..\terraform")).Path
$Region = if ($env:AWS_REGION) { $env:AWS_REGION } else { "us-east-1" }
$Project = if ($env:PROJECT) { $env:PROJECT } else { "handoff" }
$env:AWS_REGION = $Region
$TfVars = @("-var", "region=$Region", "-var", "project=$Project")

function Need([string]$Name) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "missing: $Name (see infra/aws-phase1/README.md)"
    }
}

# Run a native command and stop on a non-zero exit code (PowerShell 5 does not).
function Exec([scriptblock]$Command) {
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "command failed ($LASTEXITCODE): $Command" }
}

function Tf {
    terraform "-chdir=$TfDir" @args
    if ($LASTEXITCODE -ne 0) { throw "terraform $args failed" }
}

function TfOut([string]$Name) {
    $value = terraform "-chdir=$TfDir" output -raw $Name
    if ($LASTEXITCODE -ne 0) { throw "terraform output $Name failed" }
    return $value
}
