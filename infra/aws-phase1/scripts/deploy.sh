#!/usr/bin/env bash
# Create/update everything: ECR -> images -> all AWS resources -> wait until healthy.
# Run bootstrap-state.sh once before the first deploy.
# AUTO_APPROVE=1 skips Terraform's "yes" prompt.
source "$(dirname "$0")/common.sh"
need aws; need docker; need terraform

APPROVE=()
[ "${AUTO_APPROVE:-0}" = "1" ] && APPROVE=(-auto-approve)

echo "== 1/4 image registries (ECR)"
tf apply -input=false -auto-approve "${TF_VARS[@]}" \
  -target=aws_ecr_repository.pipeline -target=aws_ecr_repository.web

echo "== 2/4 build and push images"
"$SCRIPTS_DIR/build-and-push.sh"
TAG="$(cat "$SCRIPTS_DIR/.last-image-tag")"

echo "== 3/4 terraform apply (VPC, ALB, ECS, RDS, S3, SQS, IAM) with image tag $TAG"
tf apply -input=false "${APPROVE[@]}" "${TF_VARS[@]}" -var "image_tag=$TAG"

echo "== 4/4 waiting for the ECS services to become stable (first time: RDS takes ~10 min, then a few minutes here)"
CLUSTER="$(tf output -raw ecs_cluster)"
aws ecs wait services-stable --cluster "$CLUSTER" --services api worker web || {
  echo "not stable yet. Check: aws logs tail $(tf output -raw log_group) --since 15m" >&2
  exit 1
}
echo "ready: $(tf output -raw app_url)"
