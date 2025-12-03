#!/bin/bash
# SF2DL Deployment Script
# Deploys infrastructure and Lambda function for a Step Functions -> Durable Lambda conversion

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Default values
REGION="${AWS_REGION:-us-east-2}"
PROFILE="${AWS_PROFILE:-}"
MEMORY=256
TIMEOUT=900

usage() {
    echo "Usage: $0 [options] <definition.json> <stack-name>"
    echo ""
    echo "Options:"
    echo "  -r, --region REGION     AWS region (default: us-east-2)"
    echo "  -p, --profile PROFILE   AWS profile to use"
    echo "  -m, --memory MB         Lambda memory in MB (default: 256)"
    echo "  -t, --timeout SECONDS   Lambda timeout in seconds (default: 900)"
    echo "  -h, --help              Show this help message"
    echo ""
    echo "Example:"
    echo "  $0 --profile adfs --region us-east-2 my-workflow.json my-workflow"
    exit 1
}

log_info() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Parse arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        -r|--region)
            REGION="$2"
            shift 2
            ;;
        -p|--profile)
            PROFILE="$2"
            shift 2
            ;;
        -m|--memory)
            MEMORY="$2"
            shift 2
            ;;
        -t|--timeout)
            TIMEOUT="$2"
            shift 2
            ;;
        -h|--help)
            usage
            ;;
        *)
            if [ -z "$DEFINITION" ]; then
                DEFINITION="$1"
            elif [ -z "$STACK_NAME" ]; then
                STACK_NAME="$1"
            else
                log_error "Unknown argument: $1"
                usage
            fi
            shift
            ;;
    esac
done

# Validate required arguments
if [ -z "$DEFINITION" ] || [ -z "$STACK_NAME" ]; then
    log_error "Missing required arguments"
    usage
fi

if [ ! -f "$DEFINITION" ]; then
    log_error "Definition file not found: $DEFINITION"
    exit 1
fi

# Build AWS CLI options
AWS_OPTS="--region $REGION"
if [ -n "$PROFILE" ]; then
    AWS_OPTS="$AWS_OPTS --profile $PROFILE"
fi

# Get account ID
ACCOUNT_ID=$(aws sts get-caller-identity $AWS_OPTS --query Account --output text)
BUCKET_NAME="sf2dl-state-${ACCOUNT_ID}-${REGION}"
FUNCTION_NAME="${STACK_NAME}-lambda"
INFRA_STACK_NAME="${STACK_NAME}-infra"

log_info "Configuration:"
echo "  Definition:    $DEFINITION"
echo "  Stack Name:    $STACK_NAME"
echo "  Region:        $REGION"
echo "  Account:       $ACCOUNT_ID"
echo "  Bucket:        $BUCKET_NAME"
echo "  Function:      $FUNCTION_NAME"
echo ""

# Create temporary directory
TEMP_DIR=$(mktemp -d)
trap "rm -rf $TEMP_DIR" EXIT

OUTPUT_DIR="$TEMP_DIR/output"
PACKAGE_PATH="$TEMP_DIR/lambda.zip"

# Step 1: Convert
log_info "Step 1: Converting Step Functions definition..."
sf2dl convert "$DEFINITION" -o "$OUTPUT_DIR"

# Step 2: Package
log_info "Step 2: Creating deployment package..."
sf2dl package "$OUTPUT_DIR" -o "$PACKAGE_PATH"

# Step 3: Deploy Infrastructure
log_info "Step 3: Deploying infrastructure..."
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE_PATH="$SCRIPT_DIR/../cloudformation/durable-lambda-resources.yaml"

# Check if stack exists
if aws cloudformation describe-stacks --stack-name "$INFRA_STACK_NAME" $AWS_OPTS &>/dev/null; then
    log_info "Updating existing infrastructure stack..."
    aws cloudformation update-stack \
        --stack-name "$INFRA_STACK_NAME" \
        --template-body "file://$TEMPLATE_PATH" \
        --parameters "ParameterKey=StateBucketName,ParameterValue=$BUCKET_NAME" \
        --capabilities CAPABILITY_NAMED_IAM \
        $AWS_OPTS 2>/dev/null || log_warn "No infrastructure updates needed"
else
    log_info "Creating new infrastructure stack..."
    aws cloudformation create-stack \
        --stack-name "$INFRA_STACK_NAME" \
        --template-body "file://$TEMPLATE_PATH" \
        --parameters "ParameterKey=StateBucketName,ParameterValue=$BUCKET_NAME" \
        --capabilities CAPABILITY_NAMED_IAM \
        $AWS_OPTS

    log_info "Waiting for stack creation..."
    aws cloudformation wait stack-create-complete --stack-name "$INFRA_STACK_NAME" $AWS_OPTS
fi

# Get role ARN from stack
ROLE_ARN=$(aws cloudformation describe-stacks \
    --stack-name "$INFRA_STACK_NAME" \
    --query "Stacks[0].Outputs[?OutputKey=='LambdaRoleArn'].OutputValue" \
    --output text \
    $AWS_OPTS)

log_info "Using IAM Role: $ROLE_ARN"

# Step 4: Deploy Lambda
log_info "Step 4: Deploying Lambda function..."

# Check if function exists
if aws lambda get-function --function-name "$FUNCTION_NAME" $AWS_OPTS &>/dev/null; then
    log_info "Updating existing Lambda function..."
    aws lambda update-function-code \
        --function-name "$FUNCTION_NAME" \
        --zip-file "fileb://$PACKAGE_PATH" \
        $AWS_OPTS >/dev/null

    # Wait for update to complete
    aws lambda wait function-updated --function-name "$FUNCTION_NAME" $AWS_OPTS

    aws lambda update-function-configuration \
        --function-name "$FUNCTION_NAME" \
        --role "$ROLE_ARN" \
        --handler "handler.handler" \
        --runtime "python3.12" \
        --memory-size "$MEMORY" \
        --timeout "$TIMEOUT" \
        --environment "Variables={SF2DL_STATE_BUCKET=$BUCKET_NAME,SF2DL_REGION=$REGION}" \
        $AWS_OPTS >/dev/null
else
    log_info "Creating new Lambda function..."
    aws lambda create-function \
        --function-name "$FUNCTION_NAME" \
        --runtime "python3.12" \
        --role "$ROLE_ARN" \
        --handler "handler.handler" \
        --zip-file "fileb://$PACKAGE_PATH" \
        --memory-size "$MEMORY" \
        --timeout "$TIMEOUT" \
        --environment "Variables={SF2DL_STATE_BUCKET=$BUCKET_NAME,SF2DL_REGION=$REGION}" \
        $AWS_OPTS >/dev/null
fi

# Done
echo ""
log_info "Deployment complete!"
echo ""
echo "Lambda Function: $FUNCTION_NAME"
echo "S3 Bucket:       $BUCKET_NAME"
echo ""
echo "Test your function:"
echo "  aws lambda invoke --function-name $FUNCTION_NAME \\"
echo "    --payload '{\"action\": \"start\", \"input\": {}}' \\"
if [ -n "$PROFILE" ]; then
    echo "    --profile $PROFILE --region $REGION \\"
else
    echo "    --region $REGION \\"
fi
echo "    response.json && cat response.json"
