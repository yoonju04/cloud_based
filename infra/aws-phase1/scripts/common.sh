# Shared settings for the bash scripts. Source it; do not run it.
# Override with environment variables, e.g.  AWS_REGION=ap-northeast-2 ./deploy.sh
set -euo pipefail
SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPTS_DIR/../../.." && pwd)"
TF_DIR="$SCRIPTS_DIR/../terraform"
REGION="${AWS_REGION:-us-east-2}"
PROJECT="${PROJECT:-handoff}"
export AWS_REGION="$REGION"
TF_VARS=(-var "region=$REGION" -var "project=$PROJECT")

need() {
  command -v "$1" >/dev/null 2>&1 || { echo "missing: $1 (see infra/aws-phase1/README.md)" >&2; exit 1; }
}

tf() { terraform -chdir="$TF_DIR" "$@"; }
