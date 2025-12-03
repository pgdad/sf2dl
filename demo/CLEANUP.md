# SF2DL Demo Resources Cleanup

This document lists all AWS resources created for the SF2DL demo and provides cleanup instructions.

## AWS Account Information

- **Account ID**: 905418310510
- **Region**: us-east-2
- **Profile**: adfs

## Demo Features

This demo showcases:
- **Durable execution with AWS SDK-style decorators** (`@durable_execution`, `@durable_step`)
- **Checkpointed steps** that persist state for replay
- **Wait states** that pause execution without consuming compute
- **Order processing workflow** with tier-based routing

### Flow:
1. Validate order (checkpointed step)
2. Classify order by amount tier (checkpointed step)
3. Wait for approval (10s for high-value) or processing (5s for standard/small)
4. Approve high-value orders (checkpointed step)
5. Calculate final order (checkpointed step)

## CloudFormation Stacks

The following CloudFormation stacks were created and should be deleted in order:

### 1. Durable Lambda Stack

**Stack Name**: `sf2dl-demo-lambda`

Resources created:
- S3 Bucket: `sf2dl-demo-state-905418310510-us-east-2`
- IAM Role: `sf2dl-demo-lambda-role`
- Lambda Function: `sf2dl-demo-durable-lambda`

### 2. Step Functions Stack

**Stack Name**: `sf2dl-demo-sfn`

Resources created:
- IAM Role: `sf2dl-demo-sfn-role`
- Step Functions State Machine: `sf2dl-demo-order-processing`

## Cleanup Commands

Run the following commands to delete all resources:

```bash
# Set AWS profile and region
export AWS_PROFILE=adfs
export AWS_REGION=us-east-2

# First, empty the S3 bucket (required before stack deletion)
aws s3 rm s3://sf2dl-demo-state-905418310510-us-east-2 --recursive

# Delete the Durable Lambda stack
aws cloudformation delete-stack --stack-name sf2dl-demo-lambda

# Wait for deletion to complete
aws cloudformation wait stack-delete-complete --stack-name sf2dl-demo-lambda

# Delete the Step Functions stack
aws cloudformation delete-stack --stack-name sf2dl-demo-sfn

# Wait for deletion to complete
aws cloudformation wait stack-delete-complete --stack-name sf2dl-demo-sfn

# Verify all stacks are deleted
aws cloudformation list-stacks --stack-status-filter DELETE_COMPLETE \
  --query 'StackSummaries[?contains(StackName, `sf2dl-demo`)].[StackName, StackStatus]' \
  --output table
```

## One-liner Cleanup Script

```bash
aws s3 rm s3://sf2dl-demo-state-905418310510-us-east-2 --recursive --profile adfs --region us-east-2 && \
aws cloudformation delete-stack --stack-name sf2dl-demo-lambda --profile adfs --region us-east-2 && \
aws cloudformation wait stack-delete-complete --stack-name sf2dl-demo-lambda --profile adfs --region us-east-2 && \
aws cloudformation delete-stack --stack-name sf2dl-demo-sfn --profile adfs --region us-east-2 && \
aws cloudformation wait stack-delete-complete --stack-name sf2dl-demo-sfn --profile adfs --region us-east-2 && \
echo "All SF2DL demo resources deleted successfully"
```

## Resource Summary

| Resource Type | Resource Name/ID | Stack |
|--------------|------------------|-------|
| CloudFormation Stack | sf2dl-demo-lambda | N/A |
| CloudFormation Stack | sf2dl-demo-sfn | N/A |
| S3 Bucket | sf2dl-demo-state-905418310510-us-east-2 | sf2dl-demo-lambda |
| IAM Role | sf2dl-demo-lambda-role | sf2dl-demo-lambda |
| Lambda Function | sf2dl-demo-durable-lambda | sf2dl-demo-lambda |
| IAM Role | sf2dl-demo-sfn-role | sf2dl-demo-sfn |
| Step Functions State Machine | sf2dl-demo-order-processing | sf2dl-demo-sfn |

## Test Executions Created

The following test executions were created (these will be automatically cleaned up with the stacks):

- Step Functions Executions:
  - `1a406738-76f3-466b-8e8a-a931348a6100` (high-value order, amount=1500, 10s wait)
  - `2aab5201-52bf-4f77-8890-b5681a0edd4c` (standard order, amount=500, 5s wait)

- Durable Lambda Executions (stored in S3):
  - `exec-fdfe05cb0d7b` (high-value order with wait and approval)
  - `exec-bedc22b22d8b` (standard order with wait)
