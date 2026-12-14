#!/usr/bin/env bash
# Step 1 (once per AWS account): create the S3 bucket that keeps Terraform's
# state file, write terraform/backend.hcl, and run terraform init.
source "$(dirname "$0")/common.sh"
need aws; need terraform

ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
BUCKET="$PROJECT-tfstate-$ACCOUNT-$REGION"
echo "AWS account $ACCOUNT, region $REGION, state bucket $BUCKET"

if aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  echo "state bucket already exists"
elif [ "$REGION" = "us-east-1" ]; then
  aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" >/dev/null
else
  aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
    --create-bucket-configuration "LocationConstraint=$REGION" >/dev/null
fi
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

cat > "$TF_DIR/backend.hcl" <<EOF
bucket       = "$BUCKET"
key          = "aws-phase1/terraform.tfstate"
region       = "$REGION"
encrypt      = true
use_lockfile = true
EOF

tf init -reconfigure -input=false -backend-config=backend.hcl
echo "done: terraform is initialised with state in s3://$BUCKET"
