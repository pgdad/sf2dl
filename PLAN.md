# SP2DL: Step Functions to Durable Lambda Converter

## Overview

This project converts AWS Step Functions state machine definitions (ASL - Amazon States Language) into a single "Durable Lambda" that executes the same workflow logic within the AWS Lambda Python 3.14 runtime. The durable lambda maintains execution state across invocations, handles retries, and provides the same semantics as Step Functions.

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        SP2DL Pipeline                           │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────────┐  │
│  │ Step Function│───▶│   SP2DL      │───▶│  Durable Lambda  │  │
│  │  Definition  │    │  Converter   │    │     Package      │  │
│  │   (ASL JSON) │    │              │    │                  │  │
│  └──────────────┘    └──────────────┘    └──────────────────┘  │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────────┐
│                   Durable Lambda Architecture                   │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌─────────────┐     ┌─────────────────────────────────────┐   │
│  │   Trigger   │────▶│         Lambda Handler              │   │
│  │ (API/Event) │     │  ┌─────────────────────────────┐   │   │
│  └─────────────┘     │  │    State Machine Executor   │   │   │
│                      │  │                             │   │   │
│  ┌─────────────┐     │  │  - State Router             │   │   │
│  │     S3      │◀───▶│  │  - Task Executor            │   │   │
│  │  (State)    │     │  │  - Choice Evaluator         │   │   │
│  └─────────────┘     │  │  - Parallel/Map Handler     │   │   │
│                      │  │  - Wait Handler             │   │   │
│  ┌─────────────┐     │  │  - Error/Retry Handler      │   │   │
│  │    SQS      │◀───▶│  │                             │   │   │
│  │ (Callbacks) │     │  └─────────────────────────────┘   │   │
│  └─────────────┘     └─────────────────────────────────────┘   │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

## Project Structure

```
sp2dl/
├── src/
│   ├── sp2dl/                      # Main converter package
│   │   ├── __init__.py
│   │   ├── cli.py                  # CLI interface
│   │   ├── converter.py            # Main conversion orchestrator
│   │   ├── parser/
│   │   │   ├── __init__.py
│   │   │   ├── asl_parser.py       # ASL JSON parser
│   │   │   └── validators.py       # ASL validation
│   │   ├── codegen/
│   │   │   ├── __init__.py
│   │   │   ├── generator.py        # Python code generator
│   │   │   ├── templates/          # Jinja2 templates
│   │   │   │   ├── handler.py.j2
│   │   │   │   ├── state_machine.py.j2
│   │   │   │   └── states/
│   │   │   │       ├── task.py.j2
│   │   │   │       ├── choice.py.j2
│   │   │   │       ├── parallel.py.j2
│   │   │   │       ├── map.py.j2
│   │   │   │       ├── wait.py.j2
│   │   │   │       ├── pass.py.j2
│   │   │   │       ├── succeed.py.j2
│   │   │   │       └── fail.py.j2
│   │   │   └── state_handlers.py   # State type code generators
│   │   └── packager/
│   │       ├── __init__.py
│   │       ├── bundler.py          # Creates deployment package
│   │       └── dependencies.py     # Manages runtime deps
│   │
│   └── durable_runtime/            # Runtime library (bundled with lambda)
│       ├── __init__.py
│       ├── executor.py             # Main execution engine
│       ├── state_store.py          # S3 state persistence
│       ├── callback_handler.py     # SQS callback handling
│       ├── jsonpath.py             # JSONPath implementation
│       ├── intrinsics.py           # Step Functions intrinsic functions
│       ├── retry_handler.py        # Retry/catch logic
│       └── states/
│           ├── __init__.py
│           ├── base.py             # Base state class
│           ├── task.py             # Task state execution
│           ├── choice.py           # Choice state logic
│           ├── parallel.py         # Parallel execution
│           ├── map.py              # Map state iteration
│           ├── wait.py             # Wait state handling
│           ├── pass.py             # Pass state
│           ├── succeed.py          # Succeed state
│           └── fail.py             # Fail state
│
├── infra/
│   ├── cloudformation/
│   │   ├── durable-lambda-resources.yaml  # S3, SQS, IAM
│   │   └── lambda-deployment.yaml         # Lambda function template
│   └── scripts/
│       ├── deploy.sh               # Deployment script
│       └── create-resources.sh     # Infrastructure setup
│
├── tests/
│   ├── unit/
│   │   ├── test_parser.py
│   │   ├── test_codegen.py
│   │   └── test_runtime/
│   ├── integration/
│   │   └── test_state_machine.py
│   └── fixtures/
│       └── step_functions/         # Sample ASL definitions
│           ├── simple_sequence.json
│           ├── choice_state.json
│           ├── parallel_execution.json
│           └── map_iteration.json
│
├── examples/
│   ├── simple_workflow/
│   │   ├── definition.json         # Step Function definition
│   │   └── expected_output/        # Generated lambda code
│   └── complex_workflow/
│
├── pyproject.toml                  # Project configuration
├── requirements.txt                # Dependencies
├── requirements-dev.txt            # Dev dependencies
├── Makefile                        # Build automation
├── README.md                       # Documentation
└── PLAN.md                         # This file
```

## Implementation Phases

### Phase 1: Core Infrastructure & Parser

**Goal**: Parse and validate ASL definitions

#### Tasks:
1. **Project Setup**
   - Initialize Python project with pyproject.toml
   - Set up development environment (venv, linting, testing)
   - Create directory structure

2. **ASL Parser**
   - Parse Step Functions JSON definition
   - Build internal representation of state machine
   - Support all state types: Task, Pass, Choice, Wait, Succeed, Fail, Parallel, Map

3. **Validator**
   - Validate ASL syntax
   - Check for unsupported features
   - Validate state transitions

### Phase 2: Durable Runtime Library

**Goal**: Build the execution engine that runs in Lambda

#### Tasks:
1. **State Store (S3)**
   - Store execution state between invocations
   - Track current state, input/output, history
   - Handle concurrent executions with conditional writes (ETags)

2. **State Executor**
   - Execute each state type
   - Handle state transitions
   - Implement JSONPath processing (InputPath, OutputPath, ResultPath, Parameters)

3. **Intrinsic Functions**
   - Implement Step Functions intrinsic functions
   - States.Format, States.StringToJson, States.JsonToString
   - States.Array, States.ArrayPartition, etc.

4. **Error Handling**
   - Retry logic with exponential backoff
   - Catch blocks and error routing
   - Timeout handling

5. **Task State Handlers**
   - Lambda invocation (Resource: arn:aws:lambda:...)
   - SDK integration (Resource: arn:aws:states:::aws-sdk:...)
   - Activity tasks (callback pattern via SQS)

### Phase 3: Code Generator

**Goal**: Generate Python code from ASL definitions

#### Tasks:
1. **Template Engine**
   - Jinja2 templates for each state type
   - Handler template with router logic
   - Configuration generation

2. **Code Generator**
   - Convert parsed ASL to Python code
   - Generate state handlers
   - Generate configuration

3. **Packager**
   - Bundle runtime library
   - Bundle generated code
   - Create deployment zip

### Phase 4: CLI & Deployment

**Goal**: User-friendly tooling for conversion and deployment

#### Tasks:
1. **CLI Interface**
   - `sp2dl convert <definition.json> -o <output_dir>`
   - `sp2dl package <output_dir> -o <lambda.zip>`
   - `sp2dl deploy <lambda.zip> --stack-name <name>`

2. **CloudFormation Templates**
   - S3 bucket for state storage
   - SQS queue for callbacks
   - IAM roles and policies
   - Lambda function

3. **Deployment Scripts**
   - Infrastructure provisioning
   - Lambda deployment
   - Update mechanisms

### Phase 5: Testing & Documentation

**Goal**: Comprehensive testing and documentation

#### Tasks:
1. **Unit Tests**
   - Parser tests
   - Code generator tests
   - Runtime tests

2. **Integration Tests**
   - End-to-end workflow tests
   - AWS integration tests

3. **Documentation**
   - README with quick start
   - API documentation
   - Examples and tutorials

---

## Key Design Decisions

### 1. State Persistence Strategy

**Decision**: Use S3 for execution state

**Rationale**:
- Durable storage survives Lambda cold starts
- Supports conditional writes via ETags for concurrency control
- Cost-effective for varying payload sizes
- Unlimited storage capacity
- Native versioning support for execution history
- S3 lifecycle policies for automatic cleanup

**S3 Structure**:
```
Bucket: sp2dl-executions-{account-id}-{region}
├── executions/
│   ├── {execution_id}/
│   │   ├── state.json              # Current execution state
│   │   │   ├── execution_id: String
│   │   │   ├── current_state: String
│   │   │   ├── status: RUNNING | SUCCEEDED | FAILED | WAITING
│   │   │   ├── input: JSON
│   │   │   ├── output: JSON
│   │   │   ├── state_data: JSON (state-specific data)
│   │   │   ├── created_at: ISO8601
│   │   │   └── updated_at: ISO8601
│   │   └── history/
│   │       ├── {timestamp}-{state_name}.json  # State transition history
│   │       └── ...
│   └── ...
└── callbacks/
    └── {task_token}.json           # Pending callback tokens
```

**Concurrency Control**:
- Use S3 conditional writes with `If-Match` header (ETag)
- Optimistic locking prevents lost updates
- Retry with exponential backoff on conflicts

**Lifecycle Policy**:
- Transition to S3 Intelligent-Tiering after 30 days
- Delete completed executions after configurable TTL (default 90 days)

### 2. Long-Running Task Handling

**Decision**: Use callback pattern with SQS

**Rationale**:
- Lambda has 15-minute timeout
- Tasks may take longer (human approval, external processes)
- SQS provides reliable message delivery
- EventBridge Scheduler for Wait states

**Flow**:
1. Lambda starts task, saves state as "WAITING"
2. Lambda returns (doesn't timeout)
3. External process completes, sends callback to SQS
4. SQS triggers Lambda with callback
5. Lambda loads state, continues execution

### 3. Parallel/Map Execution

**Decision**: Sequential execution within single Lambda

**Rationale**:
- Simplifies state management
- Avoids coordination complexity
- Sufficient for most use cases
- Optional: Fan-out to multiple Lambda invocations for performance

### 4. Code Generation vs Interpretation

**Decision**: Hybrid approach - generate workflow code, interpret at runtime

**Rationale**:
- Generated code is readable and debuggable
- Runtime interpreter handles dynamic features (JSONPath, intrinsics)
- Balance between performance and flexibility

---

## Supported ASL Features

### States (Full Support)
- [x] Task - Lambda invocation, SDK calls
- [x] Pass - Pass-through with transformation
- [x] Choice - Conditional branching
- [x] Wait - Time delays (Seconds, Timestamp, SecondsPath, TimestampPath)
- [x] Succeed - Terminal success
- [x] Fail - Terminal failure
- [x] Parallel - Concurrent branches
- [x] Map - Iterate over arrays

### Data Flow
- [x] InputPath
- [x] OutputPath
- [x] ResultPath
- [x] Parameters
- [x] ResultSelector

### Error Handling
- [x] Retry with backoff
- [x] Catch and error routing
- [x] Timeout handling

### Intrinsic Functions
- [x] States.Format
- [x] States.StringToJson
- [x] States.JsonToString
- [x] States.Array
- [x] States.ArrayPartition
- [x] States.ArrayContains
- [x] States.ArrayRange
- [x] States.ArrayGetItem
- [x] States.ArrayLength
- [x] States.ArrayUnique
- [x] States.Base64Encode
- [x] States.Base64Decode
- [x] States.Hash
- [x] States.JsonMerge
- [x] States.MathRandom
- [x] States.MathAdd
- [x] States.StringSplit
- [x] States.UUID

### Limitations (Not Supported)
- [ ] Distributed Map (ItemReader from S3)
- [ ] Activities (use callback pattern instead)
- [ ] Express workflows semantics
- [ ] Step Functions console integration

---

## Deployment Process

### Prerequisites
1. AWS CLI configured
2. Python 3.14 installed
3. Docker (optional, for consistent builds)

### Step-by-Step Deployment

```bash
# 1. Install sp2dl
pip install sp2dl

# 2. Convert Step Function definition
sp2dl convert my-workflow.json -o ./output

# 3. Create deployment package
sp2dl package ./output -o lambda.zip

# 4. Deploy infrastructure (first time only)
sp2dl deploy-infra --stack-name my-workflow-infra

# 5. Deploy Lambda
sp2dl deploy lambda.zip --function-name my-durable-lambda

# Alternative: All-in-one
sp2dl deploy my-workflow.json --stack-name my-workflow
```

### CloudFormation Stack Resources
1. **S3 Bucket**: Execution state storage (with lifecycle policies)
2. **SQS Queue**: Callback messages
3. **Lambda Function**: The durable lambda
4. **IAM Role**: Lambda execution role
5. **EventBridge Rules**: For Wait states (scheduled callbacks)

---

## Example: Converting a Simple Workflow

### Input: Step Function Definition
```json
{
  "Comment": "A simple workflow",
  "StartAt": "GetUser",
  "States": {
    "GetUser": {
      "Type": "Task",
      "Resource": "arn:aws:lambda:us-east-2:123456789:function:get-user",
      "Next": "CheckAge"
    },
    "CheckAge": {
      "Type": "Choice",
      "Choices": [
        {
          "Variable": "$.age",
          "NumericGreaterThanEquals": 18,
          "Next": "Adult"
        }
      ],
      "Default": "Minor"
    },
    "Adult": {
      "Type": "Pass",
      "Result": {"status": "adult"},
      "End": true
    },
    "Minor": {
      "Type": "Pass",
      "Result": {"status": "minor"},
      "End": true
    }
  }
}
```

### Output: Generated Lambda Handler
```python
# handler.py (simplified example)
from durable_runtime import DurableExecutor, StateStore

# Generated state machine configuration
STATE_MACHINE = {
    "start_at": "GetUser",
    "states": {
        "GetUser": {
            "type": "Task",
            "resource": "arn:aws:lambda:us-east-2:123456789:function:get-user",
            "next": "CheckAge"
        },
        "CheckAge": {
            "type": "Choice",
            "choices": [
                {"variable": "$.age", "comparison": "gte", "value": 18, "next": "Adult"}
            ],
            "default": "Minor"
        },
        "Adult": {"type": "Pass", "result": {"status": "adult"}, "end": True},
        "Minor": {"type": "Pass", "result": {"status": "minor"}, "end": True}
    }
}

store = StateStore()
executor = DurableExecutor(STATE_MACHINE, store)

def handler(event, context):
    return executor.execute(event, context)
```

---

## API Endpoints

The durable lambda can be invoked via:

### Start Execution
```json
{
  "action": "start",
  "input": {"user_id": "123"}
}
```

### Get Execution Status
```json
{
  "action": "status",
  "execution_id": "exec-abc123"
}
```

### Send Callback (Task Token)
```json
{
  "action": "callback",
  "task_token": "token-xyz",
  "output": {"result": "approved"}
}
```

---

## Scripts

### convert.py
Main conversion script that:
1. Reads ASL definition
2. Validates syntax
3. Generates Python code
4. Bundles with runtime

### deploy.sh
Deployment script that:
1. Creates CloudFormation stack (if needed)
2. Packages Lambda
3. Uploads to S3
4. Updates Lambda function

### test_workflow.py
Test runner that:
1. Deploys test workflow
2. Runs execution
3. Validates output
4. Reports results

---

## Success Criteria

1. **Functional Parity**: Generated lambda produces same outputs as equivalent Step Function
2. **Durability**: Execution survives Lambda cold starts and restarts
3. **Performance**: Comparable latency to Step Functions for simple workflows
4. **Debuggability**: Clear logging and state inspection
5. **Ease of Use**: Simple CLI for conversion and deployment
