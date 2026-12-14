# Delete everything deploy.ps1 created (database, bucket contents and images included).
# The small Terraform state bucket stays; the command to remove it is printed at the end.
. "$PSScriptRoot\common.ps1"
Need terraform

Tf destroy -input=false @TfVars
Remove-Item -ErrorAction SilentlyContinue (Join-Path $ScriptsDir ".last-image-tag")
$Backend = Get-Content (Join-Path $TfDir "backend.hcl") | Where-Object { $_ -match '^bucket' }
$StateBucket = ($Backend -split '"')[1]
Write-Host "destroyed. To also delete the state bucket:"
Write-Host "  aws s3 rb s3://$StateBucket --force   (versioned objects may need emptying in the console)"
