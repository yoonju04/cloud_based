# Create/update everything: ECR -> images -> all AWS resources -> wait until healthy.
# Run bootstrap-state.ps1 once before the first deploy.
# .\deploy.ps1 -AutoApprove skips Terraform's "yes" prompt.
param([switch]$AutoApprove)
. "$PSScriptRoot\common.ps1"
Need aws; Need docker; Need terraform

Write-Host "== 1/4 image registries (ECR)"
Tf apply -input=false -auto-approve @TfVars "-target=aws_ecr_repository.pipeline" "-target=aws_ecr_repository.web"

Write-Host "== 2/4 build and push images"
& (Join-Path $ScriptsDir "build-and-push.ps1")
$Tag = (Get-Content (Join-Path $ScriptsDir ".last-image-tag")).Trim()

Write-Host "== 3/4 terraform apply (VPC, ALB, ECS, RDS, S3, SQS, IAM) with image tag $Tag"
$Approve = @()
if ($AutoApprove) { $Approve = @("-auto-approve") }
Tf apply -input=false @Approve @TfVars "-var" "image_tag=$Tag"

Write-Host "== 4/4 waiting for the ECS services to become stable (first time: RDS ~10 min, then a few minutes here)"
$Cluster = TfOut "ecs_cluster"
aws ecs wait services-stable --cluster $Cluster --services api worker web
if ($LASTEXITCODE -ne 0) {
    $LogGroup = TfOut "log_group"
    throw "not stable yet. Check: aws logs tail $LogGroup --since 15m"
}
Write-Host "ready: $(TfOut 'app_url')"
