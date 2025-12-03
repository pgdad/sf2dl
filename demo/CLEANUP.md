# SF2DL Demo Resources Cleanup

This document lists all AWS resources created for the SF2DL demo and provides cleanup instructions.

## AWS Account Information

- **Account ID**: 905418310510
- **Region**: us-east-2
- **Profile**: adfs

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
  - `54b8a813-3137-4eae-9e0e-2272d3673c1f` (high-value order, amount=1500)
  - `438d6e30-87d3-49d7-a204-c9bbab8c09d1` (standard order, amount=500)
  - `415625c1-19cd-44f3-88f1-57d69c49ac9e` (small order, amount=50)

- Durable Lambda Executions (stored in S3):
  - `exec-4f1479c70a73` (high-value order)
  - `exec-0557c23ef61d` (standard order)
  - `exec-40a4a6c855d0` (small order)
