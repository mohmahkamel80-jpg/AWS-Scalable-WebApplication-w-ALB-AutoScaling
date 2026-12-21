#!/usr/bin/env bash
# Deploy the stack and upload the static files. Extra arguments are parameter overrides, for example:
#   ./scripts/deploy.sh AlarmEmail=you@example.com EnableLoadEndpoint=true
#   ./scripts/deploy.sh DomainName=app.example.com HostedZoneId=Z123 CertificateArn=arn:aws:acm:...
set -euo pipefail
cd "$(dirname "$0")/.."

STACK_NAME="${STACK_NAME:-scalable-web}"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"

command -v aws >/dev/null || { echo "aws CLI not found" >&2; exit 1; }

echo "Deploying $STACK_NAME to $REGION. The Multi-AZ database makes the first deployment take 15-25 minutes."
aws cloudformation deploy \
  --region "$REGION" \
  --stack-name "$STACK_NAME" \
  --template-file template.yaml \
  --capabilities CAPABILITY_IAM \
  --no-fail-on-empty-changeset \
  ${1:+--parameter-overrides "$@"}

STACK_NAME="$STACK_NAME" AWS_REGION="$REGION" ./scripts/upload_static.sh

echo
aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK_NAME" \
  --query 'Stacks[0].Outputs[].[OutputKey,OutputValue]' --output table

cat <<MSG

Next steps
  python3 scripts/verify_deployment.py --stack-name $STACK_NAME --region $REGION
  python3 scripts/load_test.py --stack-name $STACK_NAME --region $REGION    (needs EnableLoadEndpoint=true)
MSG
