#!/usr/bin/env bash
# Copy static/ to the assets bucket and clear the CloudFront cache.
set -euo pipefail
cd "$(dirname "$0")/.."

STACK_NAME="${STACK_NAME:-scalable-web}"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"

output() {
  aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK_NAME" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}

BUCKET=$(output AssetsBucketName)
DISTRIBUTION=$(output CloudFrontDistributionId)

aws s3 sync static/ "s3://$BUCKET/" --region "$REGION" --delete --cache-control "public, max-age=300"
aws cloudfront create-invalidation --distribution-id "$DISTRIBUTION" --paths "/*" >/dev/null
echo "Static files uploaded to $BUCKET and the CloudFront cache was invalidated."
