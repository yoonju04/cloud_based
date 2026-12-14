# Build the pipeline (API + worker) and web images and push them to ECR.
# Usage: .\build-and-push.ps1 [-Tag <tag>]   (default: git commit + time)
param([string]$Tag = "")
. "$PSScriptRoot\common.ps1"
Need aws; Need docker; Need terraform

if (-not $Tag) {
    $Commit = (git -C $RepoRoot rev-parse --short HEAD)
    $Tag = "$Commit-$(Get-Date -Format yyyyMMddHHmmss)"
}
$PipelineRepo = TfOut "ecr_pipeline_url"
$WebRepo = TfOut "ecr_web_url"
$Registry = $PipelineRepo.Split("/")[0]

# Pipe inside cmd.exe: Windows PowerShell 5.1 re-encodes text piped between
# native programs, and ECR then answers the login with 400 Bad Request.
Exec { cmd /c "aws ecr get-login-password --region $Region | docker login --username AWS --password-stdin $Registry" }

# Fargate runs x86_64 (linux/amd64) here.
Exec { docker build --platform linux/amd64 -f (Join-Path $RepoRoot "pipeline\Dockerfile") -t "${PipelineRepo}:$Tag" $RepoRoot }
Exec { docker build --platform linux/amd64 -t "${WebRepo}:$Tag" (Join-Path $RepoRoot "apps\web") }
Exec { docker push "${PipelineRepo}:$Tag" }
Exec { docker push "${WebRepo}:$Tag" }

Set-Content -Encoding ascii (Join-Path $ScriptsDir ".last-image-tag") $Tag
Write-Host "pushed tag $Tag"
