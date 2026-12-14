# Apply a change to allowed_cidrs (who may open the page) without rebuilding images.
# Edit terraform\terraform.tfvars first, then run this. It keeps the image tag of
# the last deploy, so only the ALB ingress rules change (about a minute).
# .\update-access.ps1 -AutoApprove skips Terraform's "yes" prompt.
param([switch]$AutoApprove)
. "$PSScriptRoot\common.ps1"
Need terraform

$TagFile = Join-Path $ScriptsDir ".last-image-tag"
if (-not (Test-Path $TagFile)) { throw "no .last-image-tag: run .\deploy.ps1 first (it records the image tag)" }
$Tag = (Get-Content $TagFile).Trim()

$Approve = @()
if ($AutoApprove) { $Approve = @("-auto-approve") }
Tf apply -input=false @Approve @TfVars "-var" "image_tag=$Tag" "-target=aws_vpc_security_group_ingress_rule.alb_http"
Write-Host "allowed: $(TfOut 'app_url') is open to the allowed_cidrs in terraform.tfvars"
