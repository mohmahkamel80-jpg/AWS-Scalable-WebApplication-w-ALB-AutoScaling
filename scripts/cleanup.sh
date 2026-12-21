#!/usr/bin/env bash
# Delete the stack. Asks first. Takes 10-20 minutes (NAT gateways, load balancer, Multi-AZ database).
set -euo pipefail

STACK_NAME="${STACK_NAME:-scalable-web}"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"

read -r -p "Delete stack '$STACK_NAME' in $REGION, including the database? [y/N] " answer
[[ "$answer" == "y" || "$answer" == "Y" ]] || { echo "Cancelled."; exit 0; }

BUCKET=$(aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs[?OutputKey=='AssetsBucketName'].OutputValue" --output text 2>/dev/null || true)
if [[ -n "$BUCKET" && "$BUCKET" != "None" ]]; then
  echo "Emptying $BUCKET..."
  aws s3 rm "s3://$BUCKET" --recursive --region "$REGION" >/dev/null
fi

aws cloudformation delete-stack --region "$REGION" --stack-name "$STACK_NAME"
aws cloudformation wait stack-delete-complete --region "$REGION" --stack-name "$STACK_NAME"
echo "Done. CloudWatch log groups for the database logs may remain; delete them in the console if you do not want them."
