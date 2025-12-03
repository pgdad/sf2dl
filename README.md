# SF2DL - Step Functions to Durable Lambda

Convert AWS Step Functions definitions to Durable Lambda functions with SDK-style decorators.

SF2DL generates Python Lambda handlers that replicate Step Functions workflow logic using a checkpoint-and-replay execution pattern. The generated code uses decorators similar to the AWS Durable Execution SDK, enabling long-running workflows without Step Functions.

## Features

- **Full ASL Support**: Parses Amazon States Language (ASL) definitions
- **SDK-Style Output**: Generates `@durable_execution` and `@durable_step` decorated handlers
- **Durable Wait States**: `context.wait()` pauses execution without compute charges
- **Checkpointed Steps**: Each `context.step()` persists state for replay on failure
- **S3 State Storage**: Execution state stored in S3 with optimistic locking
- **All State Types**: Pass, Task, Choice, Wait, Succeed, Fail, Parallel, Map
- **Intrinsic Functions**: All 18 States.* functions implemented
- **JSONPath Support**: InputPath, OutputPath, ResultPath, Parameters, ResultSelector

## Installation

```bash
# Clone the repository
git clone https://github.com/your-org/sf2dl.git
cd sf2dl

# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install in development mode
pip install -e .
```

## Quick Start

### 1. Define your Step Functions workflow

```json
{
  "Comment": "Order processing workflow",
  "StartAt": "ValidateOrder",
  "States": {
    "ValidateOrder": {
      "Type": "Pass",
      "Parameters": {
        "orderId.$": "$.orderId",
        "validated": true
      },
      "Next": "CheckAmount"
    },
    "CheckAmount": {
      "Type": "Choice",
      "Choices": [
        {
          "Variable": "$.amount",
          "NumericGreaterThan": 1000,
          "Next": "HighValueOrder"
        }
      ],
      "Default": "StandardOrder"
    },
    "HighValueOrder": {
      "Type": "Pass",
      "Result": {"tier": "high-value"},
      "Next": "WaitForApproval"
    },
    "StandardOrder": {
      "Type": "Pass",
      "Result": {"tier": "standard"},
      "Next": "ProcessOrder"
    },
    "WaitForApproval": {
      "Type": "Wait",
      "Seconds": 300,
      "Next": "ProcessOrder"
    },
    "ProcessOrder": {
      "Type": "Pass",
      "Result": {"status": "processed"},
      "End": true
    }
  }
}
```

### 2. Convert to Durable Lambda

```bash
# Convert the workflow
sf2dl convert workflow.json --output ./generated

# Package with dependencies
sf2dl package ./generated --output lambda.zip
```

### 3. Generated Handler

The generator produces SDK-style code:

```python
from durable_runtime import (
    durable_execution,
    durable_step,
    Duration,
    DurableContext,
    StepContext,
)

@durable_step
def validate_order(step_context: StepContext, data: dict) -> dict:
    """ValidateOrder state"""
    return _apply_parameters(data, {'orderId.$': '$.orderId', 'validated': True})

@durable_step
def high_value_order(step_context: StepContext, data: dict) -> dict:
    """HighValueOrder state"""
    return {"tier": "high-value"}

@durable_execution
def handler(event: dict, context: DurableContext) -> dict:
    data = event
    current_state = 'ValidateOrder'

    while current_state:
        if current_state == 'ValidateOrder':
            data = context.step(validate_order(data), name='ValidateOrder')
            current_state = 'CheckAmount'
        elif current_state == 'CheckAmount':
            current_state = _evaluate_check_amount(data)
        elif current_state == 'WaitForApproval':
            context.wait(Duration.from_seconds(300))
            current_state = 'ProcessOrder'
        # ... more states

    return data
```

### 4. Deploy to AWS

```bash
# Deploy infrastructure (S3 bucket, IAM role, Lambda)
sf2dl deploy-infra --stack-name my-workflow

# Deploy the Lambda code
sf2dl deploy lambda.zip --stack-name my-workflow
```

## CLI Commands

| Command | Description |
|---------|-------------|
| `sf2dl convert <file> --output <dir>` | Convert Step Functions JSON to Lambda handler |
| `sf2dl package <dir> --output <zip>` | Package handler with dependencies |
| `sf2dl deploy-infra --stack-name <name>` | Deploy CloudFormation infrastructure |
| `sf2dl deploy <zip> --stack-name <name>` | Deploy Lambda code |
| `sf2dl all <file> --stack-name <name>` | Convert, package, and deploy |

## Durable Runtime SDK

The generated handlers use the durable runtime SDK:

### Decorators

```python
@durable_execution
def handler(event, context: DurableContext):
    """Main handler - enables checkpoint-and-replay"""
    pass

@durable_step
def my_step(step_context: StepContext, data):
    """Checkpointed step function"""
    return processed_data
```

### DurableContext Methods

```python
# Execute a checkpointed step
result = context.step(my_step(data), name='step_name')

# Wait without compute charges
context.wait(Duration.from_seconds(60))
context.wait(Duration.from_minutes(5))
context.wait(Duration.from_hours(1))

# Parallel execution (sequential in current implementation)
results = context.parallel(branch1, branch2, branch3)
```

### Invoking the Lambda

```python
import boto3

lambda_client = boto3.client('lambda')

# Start new execution
response = lambda_client.invoke(
    FunctionName='my-durable-lambda',
    Payload=json.dumps({
        'orderId': 'ORD-001',
        'amount': 1500
    })
)

# Result includes execution_id for tracking
result = json.loads(response['Payload'].read())
# {'execution_id': 'exec-abc123', 'status': 'SUCCEEDED', 'output': {...}}
```

## State Type Support

| State Type | Support | Notes |
|------------|---------|-------|
| Pass | Full | Parameters, Result, ResultPath |
| Task | Partial | Generates TODO for resource invocation |
| Choice | Full | All comparison operators, And/Or/Not |
| Wait | Full | Seconds, SecondsPath, Timestamp, TimestampPath |
| Succeed | Full | Terminal state |
| Fail | Full | Error and Cause |
| Parallel | Partial | Sequential execution, TODO for true parallel |
| Map | Partial | TODO for item iteration |

## Intrinsic Functions

All Step Functions intrinsic functions are implemented:

- `States.Format` - String formatting
- `States.StringToJson` / `States.JsonToString` - JSON conversion
- `States.Array` - Array creation
- `States.ArrayPartition` / `States.ArrayContains` / `States.ArrayRange`
- `States.ArrayGetItem` / `States.ArrayLength` / `States.ArrayUnique`
- `States.Base64Encode` / `States.Base64Decode`
- `States.Hash` - MD5, SHA-1, SHA-256, SHA-384, SHA-512
- `States.JsonMerge` - Deep merge objects
- `States.MathRandom` / `States.MathAdd`
- `States.StringSplit`
- `States.UUID`

## Project Structure

```
sf2dl/
├── src/
│   ├── sf2dl/                    # Converter package
│   │   ├── parser/               # ASL parser and validator
│   │   ├── codegen/              # Code generator with templates
│   │   ├── packager/             # Lambda packaging
│   │   └── cli.py                # CLI interface
│   └── durable_runtime/          # Runtime library
│       ├── sdk.py                # @durable_execution, @durable_step
│       ├── executor.py           # Legacy executor (DurableExecutor)
│       ├── state_store.py        # S3 state persistence
│       ├── intrinsics.py         # States.* functions
│       ├── jsonpath.py           # JSONPath processing
│       └── states/               # State type handlers
├── tests/                        # Test suite
│   ├── fixtures/                 # Step Functions test definitions
│   ├── unit/                     # Unit tests
│   └── integration/              # Integration tests
├── demo/                         # Demo workflow and generated code
└── infra/                        # CloudFormation templates
```

## Configuration

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `SF2DL_STATE_BUCKET` | S3 bucket for execution state | Required |
| `SF2DL_REGION` | AWS region | `AWS_REGION` or `us-east-2` |
| `LOG_LEVEL` | Logging level | `INFO` |

### Lambda Environment

The deployed Lambda requires:
- S3 bucket for state storage
- IAM role with S3 read/write permissions
- Timeout appropriate for workflow (recommend 15 minutes)

## Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest tests/ -v

# Run with coverage
pytest tests/ --cov=src --cov-report=term-missing

# Type checking
mypy src/
```

## Comparison: Step Functions vs Durable Lambda

| Aspect | Step Functions | Durable Lambda |
|--------|---------------|----------------|
| Pricing | Per state transition | Per compute time |
| Max duration | 1 year | Lambda timeout (15 min max) |
| Wait states | Free (no compute) | Free (checkpoint + reschedule) |
| Debugging | AWS Console | CloudWatch Logs |
| Local testing | Step Functions Local | Direct Python execution |
| Vendor lock-in | AWS-specific | Portable with runtime |

## License

MIT

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes with tests
4. Submit a pull request
