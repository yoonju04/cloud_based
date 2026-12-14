#!/usr/bin/env bash
# Apply a change to allowed_cidrs (who may open the page) without rebuilding images.
# Edit terraform/terraform.tfvars first, then run this. It keeps the image tag of
# the last deploy, so only the ALB ingress rules change (about a minute).
# AUTO_APPROVE=1 skips Terraform's "yes" prompt.
source "$(dirname "$0")/common.sh"
need terraform

TAG_FILE="$SCRIPTS_DIR/.last-image-tag"
[ -f "$TAG_FILE" ] || { echo "no .last-image-tag: run ./deploy.sh first (it records the image tag)" >&2; exit 1; }
TAG="$(tr -d '[:space:]' < "$TAG_FILE")"

APPROVE=()
[ "${AUTO_APPROVE:-0}" = "1" ] && APPROVE=(-auto-approve)

tf apply -input=false "${APPROVE[@]}" "${TF_VARS[@]}" -var "image_tag=$TAG" -target=aws_vpc_security_group_ingress_rule.alb_http
echo "allowed: $(tf output -raw app_url) is open to the allowed_cidrs in terraform.tfvars"
