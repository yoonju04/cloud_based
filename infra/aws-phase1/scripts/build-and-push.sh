#!/usr/bin/env bash
# Build the pipeline (API + worker) and web images and push them to ECR.
# Usage: ./build-and-push.sh [tag]     (default tag: git commit + time)
source "$(dirname "$0")/common.sh"
need aws; need docker; need terraform

TAG="${1:-$(git -C "$REPO_ROOT" rev-parse --short HEAD)-$(date +%Y%m%d%H%M%S)}"
PIPELINE_REPO="$(tf output -raw ecr_pipeline_url)"
WEB_REPO="$(tf output -raw ecr_web_url)"
REGISTRY="${PIPELINE_REPO%%/*}"

aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY"

# Fargate runs x86_64 (linux/amd64) here, so build for that even on an ARM laptop.
docker build --platform linux/amd64 -f "$REPO_ROOT/pipeline/Dockerfile" -t "$PIPELINE_REPO:$TAG" "$REPO_ROOT"
docker build --platform linux/amd64 -t "$WEB_REPO:$TAG" "$REPO_ROOT/apps/web"
docker push "$PIPELINE_REPO:$TAG"
docker push "$WEB_REPO:$TAG"

echo "$TAG" > "$SCRIPTS_DIR/.last-image-tag"
echo "pushed tag $TAG"
