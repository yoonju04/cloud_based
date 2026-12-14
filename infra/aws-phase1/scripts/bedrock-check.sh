#!/usr/bin/env bash
# One Bedrock call from your own AWS login, before deploying. It proves the
# model ID is right and model access is granted (first call may subscribe the model).
# Usage: ./bedrock-check.sh [model-id]
source "$(dirname "$0")/common.sh"
need aws
MODEL="${1:-us.anthropic.claude-haiku-4-5-20251001-v1:0}"
MSG="$(mktemp)"
echo '[{"role":"user","content":[{"text":"Reply with the single word: ok"}]}]' > "$MSG"
aws bedrock-runtime converse --region "$REGION" --model-id "$MODEL" \
  --messages "file://$MSG" --query 'output.message.content[0].text' --output text
rm -f "$MSG"
