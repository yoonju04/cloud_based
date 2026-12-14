#!/usr/bin/env bash
# Delete everything deploy.sh created (database, bucket contents and images included).
# The small Terraform state bucket stays; the command to remove it is printed at the end.
source "$(dirname "$0")/common.sh"
need terraform

tf destroy -input=false "${TF_VARS[@]}"
rm -f "$SCRIPTS_DIR/.last-image-tag"
echo "destroyed. To also delete the state bucket:"
echo "  aws s3 rb s3://$(sed -n 's/^bucket *= *"\(.*\)"/\1/p' "$TF_DIR/backend.hcl") --force   (versioned objects may need emptying in the console)"
