# Step 1 (once per AWS account): create the S3 bucket that keeps Terraform's
# state file, write terraform\backend.hcl, and run terraform init.
. "$PSScriptRoot\common.ps1"
Need aws; Need terraform

$Account = (aws sts get-caller-identity --query Account --output text)
if ($LASTEXITCODE -ne 0) { throw "aws login failed: run 'aws configure' first" }
$Bucket = "$Project-tfstate-$Account-$Region"
Write-Host "AWS account $Account, region $Region, state bucket $Bucket"

# Windows PowerShell 5 turns redirected stderr into an error under "Stop", so relax it for this probe.
$ErrorActionPreference = "Continue"
aws s3api head-bucket --bucket $Bucket 2>$null
$Exists = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = "Stop"
if ($Exists) {
    Write-Host "state bucket already exists"
} elseif ($Region -eq "us-east-1") {
    Exec { aws s3api create-bucket --bucket $Bucket --region $Region | Out-Null }
} else {
    Exec { aws s3api create-bucket --bucket $Bucket --region $Region --create-bucket-configuration "LocationConstraint=$Region" | Out-Null }
}
Exec { aws s3api put-bucket-versioning --bucket $Bucket --versioning-configuration Status=Enabled }
Exec { aws s3api put-public-access-block --bucket $Bucket --public-access-block-configuration "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true" }

@"
bucket       = "$Bucket"
key          = "aws-phase1/terraform.tfstate"
region       = "$Region"
encrypt      = true
use_lockfile = true
"@ | Set-Content -Encoding ascii (Join-Path $TfDir "backend.hcl")

Tf init -reconfigure -input=false "-backend-config=backend.hcl"
Write-Host "done: terraform is initialised with state in s3://$Bucket"
