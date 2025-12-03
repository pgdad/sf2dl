"""Integration tests for state machine execution with mocked AWS services."""

import json
import os
import pytest
from pathlib import Path
from unittest.mock import MagicMock, patch

import boto3
from moto import mock_aws

from sf2dl.parser import parse_asl
from sf2dl.codegen import CodeGenerator
from durable_runtime.executor import DurableExecutor
from durable_runtime.state_store import S3StateStore, ExecutionStatus


FIXTURES_DIR = Path(__file__).parent.parent / "fixtures" / "step_functions"


@pytest.fixture
def aws_credentials():
    """Mock AWS credentials for moto."""
    os.environ["AWS_ACCESS_KEY_ID"] = "testing"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
    os.environ["AWS_SECURITY_TOKEN"] = "testing"
    os.environ["AWS_SESSION_TOKEN"] = "testing"
    os.environ["AWS_DEFAULT_REGION"] = "us-east-2"


@pytest.fixture
def s3_bucket(aws_credentials):
    """Create a mock S3 bucket."""
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-2")
        s3.create_bucket(
            Bucket="test-state-bucket",
            CreateBucketConfiguration={"LocationConstraint": "us-east-2"}
        )
        yield "test-state-bucket"


@pytest.fixture
def state_store(s3_bucket):
    """Create a state store with mocked S3."""
    return S3StateStore(
        bucket_name=s3_bucket,
        region="us-east-2",
    )


class TestSimpleSequence:
    """Test simple sequential workflows."""

    def test_pass_state_sequence(self, state_store):
        """Test execution of Pass states in sequence."""
        definition = {
            "StartAt": "Step1",
            "States": {
                "Step1": {
                    "Type": "Pass",
                    "Result": {"step": 1},
                    "Next": "Step2"
                },
                "Step2": {
                    "Type": "Pass",
                    "Result": {"step": 2},
                    "Next": "Step3"
                },
                "Step3": {
                    "Type": "Pass",
                    "Result": {"step": 3},
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)

        executor = DurableExecutor(config, state_store)
        result = executor.execute({"action": "start", "input": {}})

        assert result["status"] == "SUCCEEDED"
        assert result["output"] == {"step": 3}

    def test_pass_with_result_path(self, state_store):
        """Test Pass state with ResultPath."""
        definition = {
            "StartAt": "AddField",
            "States": {
                "AddField": {
                    "Type": "Pass",
                    "Result": {"added": True},
                    "ResultPath": "$.newField",
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)

        executor = DurableExecutor(config, state_store)
        result = executor.execute({
            "action": "start",
            "input": {"original": "data"}
        })

        assert result["status"] == "SUCCEEDED"
        assert result["output"]["original"] == "data"
        assert result["output"]["newField"] == {"added": True}


class TestChoiceState:
    """Test Choice state with various conditions."""

    def test_string_equals(self, state_store):
        """Test StringEquals condition."""
        definition = {
            "StartAt": "CheckType",
            "States": {
                "CheckType": {
                    "Type": "Choice",
                    "Choices": [
                        {
                            "Variable": "$.type",
                            "StringEquals": "premium",
                            "Next": "Premium"
                        }
                    ],
                    "Default": "Standard"
                },
                "Premium": {
                    "Type": "Pass",
                    "Result": {"tier": "premium"},
                    "End": True
                },
                "Standard": {
                    "Type": "Pass",
                    "Result": {"tier": "standard"},
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        # Test premium path
        result = executor.execute({
            "action": "start",
            "input": {"type": "premium"}
        })
        assert result["output"]["tier"] == "premium"

        # Test default path
        result = executor.execute({
            "action": "start",
            "input": {"type": "basic"}
        })
        assert result["output"]["tier"] == "standard"

    def test_numeric_comparisons(self, state_store):
        """Test numeric comparison conditions."""
        definition = {
            "StartAt": "CheckScore",
            "States": {
                "CheckScore": {
                    "Type": "Choice",
                    "Choices": [
                        {
                            "Variable": "$.score",
                            "NumericGreaterThanEquals": 90,
                            "Next": "A"
                        },
                        {
                            "Variable": "$.score",
                            "NumericGreaterThanEquals": 80,
                            "Next": "B"
                        },
                        {
                            "Variable": "$.score",
                            "NumericGreaterThanEquals": 70,
                            "Next": "C"
                        }
                    ],
                    "Default": "F"
                },
                "A": {"Type": "Pass", "Result": {"grade": "A"}, "End": True},
                "B": {"Type": "Pass", "Result": {"grade": "B"}, "End": True},
                "C": {"Type": "Pass", "Result": {"grade": "C"}, "End": True},
                "F": {"Type": "Pass", "Result": {"grade": "F"}, "End": True}
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        assert executor.execute({"action": "start", "input": {"score": 95}})["output"]["grade"] == "A"
        assert executor.execute({"action": "start", "input": {"score": 85}})["output"]["grade"] == "B"
        assert executor.execute({"action": "start", "input": {"score": 75}})["output"]["grade"] == "C"
        assert executor.execute({"action": "start", "input": {"score": 50}})["output"]["grade"] == "F"

    def test_boolean_and_null_checks(self, state_store):
        """Test Boolean and null checking conditions."""
        definition = {
            "StartAt": "Check",
            "States": {
                "Check": {
                    "Type": "Choice",
                    "Choices": [
                        {
                            "Variable": "$.enabled",
                            "BooleanEquals": True,
                            "Next": "Enabled"
                        },
                        {
                            "Variable": "$.value",
                            "IsNull": True,
                            "Next": "NullValue"
                        }
                    ],
                    "Default": "Other"
                },
                "Enabled": {"Type": "Pass", "Result": {"status": "enabled"}, "End": True},
                "NullValue": {"Type": "Pass", "Result": {"status": "null"}, "End": True},
                "Other": {"Type": "Pass", "Result": {"status": "other"}, "End": True}
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        assert executor.execute({"action": "start", "input": {"enabled": True}})["output"]["status"] == "enabled"
        assert executor.execute({"action": "start", "input": {"value": None}})["output"]["status"] == "null"
        # When $.value is not present, IsNull returns True (since extracted value is None)
        # To test "Other", we need to provide values that don't match any condition
        assert executor.execute({"action": "start", "input": {"enabled": False, "value": "not-null"}})["output"]["status"] == "other"

    def test_and_or_not_combinators(self, state_store):
        """Test And/Or/Not boolean combinators."""
        definition = {
            "StartAt": "Check",
            "States": {
                "Check": {
                    "Type": "Choice",
                    "Choices": [
                        {
                            "And": [
                                {"Variable": "$.age", "NumericGreaterThanEquals": 21},
                                {"Variable": "$.hasId", "BooleanEquals": True}
                            ],
                            "Next": "CanPurchase"
                        },
                        {
                            "Or": [
                                {"Variable": "$.role", "StringEquals": "admin"},
                                {"Variable": "$.role", "StringEquals": "manager"}
                            ],
                            "Next": "HasAccess"
                        },
                        {
                            "Not": {
                                "Variable": "$.banned",
                                "BooleanEquals": True
                            },
                            "Next": "NotBanned"
                        }
                    ],
                    "Default": "Denied"
                },
                "CanPurchase": {"Type": "Pass", "Result": {"can": "purchase"}, "End": True},
                "HasAccess": {"Type": "Pass", "Result": {"has": "access"}, "End": True},
                "NotBanned": {"Type": "Pass", "Result": {"not": "banned"}, "End": True},
                "Denied": {"Type": "Pass", "Result": {"status": "denied"}, "End": True}
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        # And condition
        result = executor.execute({"action": "start", "input": {"age": 25, "hasId": True}})
        assert result["output"]["can"] == "purchase"

        # Or condition
        result = executor.execute({"action": "start", "input": {"role": "admin"}})
        assert result["output"]["has"] == "access"

        # Not condition
        result = executor.execute({"action": "start", "input": {"banned": False}})
        assert result["output"]["not"] == "banned"


class TestParallelState:
    """Test Parallel state execution."""

    def test_basic_parallel(self, state_store):
        """Test basic parallel execution."""
        definition = {
            "StartAt": "Parallel",
            "States": {
                "Parallel": {
                    "Type": "Parallel",
                    "Branches": [
                        {
                            "StartAt": "Branch1",
                            "States": {
                                "Branch1": {
                                    "Type": "Pass",
                                    "Result": {"branch": 1},
                                    "End": True
                                }
                            }
                        },
                        {
                            "StartAt": "Branch2",
                            "States": {
                                "Branch2": {
                                    "Type": "Pass",
                                    "Result": {"branch": 2},
                                    "End": True
                                }
                            }
                        }
                    ],
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({"action": "start", "input": {}})

        assert result["status"] == "SUCCEEDED"
        assert len(result["output"]) == 2
        assert {"branch": 1} in result["output"]
        assert {"branch": 2} in result["output"]

    def test_parallel_with_multiple_steps(self, state_store):
        """Test parallel branches with multiple steps each."""
        sm = parse_asl(FIXTURES_DIR / "parallel_execution.json")
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({"action": "start", "input": {}})

        assert result["status"] == "SUCCEEDED"
        # The output should have allBranches with results from all 3 branches
        assert "allBranches" in result["output"]


class TestMapState:
    """Test Map state iteration."""

    def test_basic_map(self, state_store):
        """Test basic Map state iteration."""
        definition = {
            "StartAt": "Map",
            "States": {
                "Map": {
                    "Type": "Map",
                    "ItemsPath": "$.items",
                    "ItemProcessor": {
                        "StartAt": "Process",
                        "States": {
                            "Process": {
                                "Type": "Pass",
                                "Parameters": {
                                    "processed.$": "$",
                                    "doubled.$": "States.MathAdd($, $)"
                                },
                                "End": True
                            }
                        }
                    },
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({
            "action": "start",
            "input": {"items": [1, 2, 3]}
        })

        assert result["status"] == "SUCCEEDED"
        assert len(result["output"]) == 3

    def test_map_with_item_selector(self, state_store):
        """Test Map state with ItemSelector."""
        definition = {
            "StartAt": "Map",
            "States": {
                "Map": {
                    "Type": "Map",
                    "ItemsPath": "$.records",
                    "ItemSelector": {
                        "index.$": "$$.Map.Item.Index",
                        "data.$": "$$.Map.Item.Value"
                    },
                    "ItemProcessor": {
                        "StartAt": "Transform",
                        "States": {
                            "Transform": {
                                "Type": "Pass",
                                "End": True
                            }
                        }
                    },
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({
            "action": "start",
            "input": {"records": ["a", "b", "c"]}
        })

        assert result["status"] == "SUCCEEDED"
        assert len(result["output"]) == 3
        # Each item should have index and data
        for i, item in enumerate(result["output"]):
            assert item["index"] == i


class TestWaitState:
    """Test Wait state execution."""

    def test_wait_seconds(self, state_store):
        """Test Wait with fixed seconds (short duration)."""
        definition = {
            "StartAt": "Wait",
            "States": {
                "Wait": {
                    "Type": "Wait",
                    "Seconds": 1,
                    "Next": "Done"
                },
                "Done": {
                    "Type": "Pass",
                    "Result": {"waited": True},
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({"action": "start", "input": {}})

        assert result["status"] == "SUCCEEDED"
        assert result["output"]["waited"] is True

    def test_wait_seconds_path(self, state_store):
        """Test Wait with SecondsPath."""
        definition = {
            "StartAt": "Wait",
            "States": {
                "Wait": {
                    "Type": "Wait",
                    "SecondsPath": "$.waitTime",
                    "Next": "Done"
                },
                "Done": {
                    "Type": "Pass",
                    "Result": {"waited": True},
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({
            "action": "start",
            "input": {"waitTime": 1}
        })

        assert result["status"] == "SUCCEEDED"
        assert result["output"]["waited"] is True


class TestSucceedFailStates:
    """Test Succeed and Fail terminal states."""

    def test_succeed_state(self, state_store):
        """Test Succeed state."""
        definition = {
            "StartAt": "Check",
            "States": {
                "Check": {
                    "Type": "Choice",
                    "Choices": [
                        {
                            "Variable": "$.valid",
                            "BooleanEquals": True,
                            "Next": "Success"
                        }
                    ],
                    "Default": "Fail"
                },
                "Success": {
                    "Type": "Succeed"
                },
                "Fail": {
                    "Type": "Fail",
                    "Error": "ValidationError",
                    "Cause": "Input is not valid"
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({
            "action": "start",
            "input": {"valid": True}
        })

        assert result["status"] == "SUCCEEDED"

    def test_fail_state(self, state_store):
        """Test Fail state."""
        definition = {
            "StartAt": "AlwaysFail",
            "States": {
                "AlwaysFail": {
                    "Type": "Fail",
                    "Error": "IntentionalError",
                    "Cause": "This workflow always fails"
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({"action": "start", "input": {}})

        assert result["status"] == "FAILED"
        assert result["error"]["Error"] == "FailStateError"


class TestDataTransformations:
    """Test data transformations with JSONPath and intrinsics."""

    def test_input_path(self, state_store):
        """Test InputPath transformation."""
        definition = {
            "StartAt": "Extract",
            "States": {
                "Extract": {
                    "Type": "Pass",
                    "InputPath": "$.data.nested",
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({
            "action": "start",
            "input": {"data": {"nested": {"value": 42}}}
        })

        assert result["output"] == {"value": 42}

    def test_output_path(self, state_store):
        """Test OutputPath transformation."""
        definition = {
            "StartAt": "Process",
            "States": {
                "Process": {
                    "Type": "Pass",
                    "Result": {"result": {"important": True}, "extra": "ignored"},
                    "OutputPath": "$.result",
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({"action": "start", "input": {}})

        assert result["output"] == {"important": True}

    def test_parameters_with_intrinsics(self, state_store):
        """Test Parameters with intrinsic functions."""
        definition = {
            "StartAt": "Transform",
            "States": {
                "Transform": {
                    "Type": "Pass",
                    "Parameters": {
                        "formatted.$": "States.Format('Hello, {}!', $.name)",
                        "arrayLen.$": "States.ArrayLength($.items)",
                        "uuid.$": "States.UUID()",
                        "sum.$": "States.MathAdd($.a, $.b)"
                    },
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({
            "action": "start",
            "input": {
                "name": "World",
                "items": [1, 2, 3],
                "a": 10,
                "b": 20
            }
        })

        assert result["output"]["formatted"] == "Hello, World!"
        assert result["output"]["arrayLen"] == 3
        assert len(result["output"]["uuid"]) == 36  # UUID format
        assert result["output"]["sum"] == 30


class TestExecutionStatus:
    """Test execution status and continuation."""

    def test_get_execution_status(self, state_store):
        """Test retrieving execution status."""
        definition = {
            "StartAt": "Step1",
            "States": {
                "Step1": {
                    "Type": "Pass",
                    "Result": {"done": True},
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        # Start execution
        result = executor.execute({
            "action": "start",
            "input": {},
            "execution_id": "test-exec-1"
        })

        # Get status
        status = executor.execute({
            "action": "status",
            "execution_id": "test-exec-1"
        })

        assert status["execution_id"] == "test-exec-1"
        assert status["status"] == "SUCCEEDED"

    def test_execution_history(self, state_store):
        """Test execution history is recorded."""
        definition = {
            "StartAt": "Step1",
            "States": {
                "Step1": {
                    "Type": "Pass",
                    "Next": "Step2"
                },
                "Step2": {
                    "Type": "Pass",
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        result = executor.execute({
            "action": "start",
            "input": {},
            "execution_id": "test-exec-history"
        })

        # Check history was recorded
        history = state_store.get_history("test-exec-history")
        assert len(history) > 0

        # Should have events for both states
        event_types = [e.event_type for e in history]
        assert "STATE_ENTERED" in event_types


class TestComplexWorkflows:
    """Test complex workflow patterns."""

    def test_choice_with_fallback(self, state_store):
        """Test Choice state with various conditions from fixture."""
        sm = parse_asl(FIXTURES_DIR / "choice_state.json")
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        # Test premium path (first choice rule)
        result = executor.execute({
            "action": "start",
            "input": {"type": "premium"}
        })
        assert result["status"] == "SUCCEEDED"
        assert result["output"]["tier"] == "premium"

        # Test standard path (second choice rule)
        result = executor.execute({
            "action": "start",
            "input": {"type": "standard"}
        })
        assert result["status"] == "SUCCEEDED"
        assert result["output"]["tier"] == "standard"

        # Test adult with consent path (And condition)
        result = executor.execute({
            "action": "start",
            "input": {"age": 25, "hasConsent": True}
        })
        assert result["status"] == "SUCCEEDED"
        assert result["output"]["verified"] is True

        # Test high priority path (Or condition)
        result = executor.execute({
            "action": "start",
            "input": {"priority": "urgent"}
        })
        assert result["status"] == "SUCCEEDED"
        assert result["output"]["expedited"] is True

    def test_succeed_fail_workflow(self, state_store):
        """Test workflow with Succeed and Fail states."""
        sm = parse_asl(FIXTURES_DIR / "succeed_fail_states.json")
        generator = CodeGenerator()
        config = generator._generate_config(sm)
        executor = DurableExecutor(config, state_store)

        # Test success path
        result = executor.execute({
            "action": "start",
            "input": {"valid": True, "authorized": True, "action": "create"}
        })
        assert result["status"] == "SUCCEEDED"

        # Test failure path - invalid input
        result = executor.execute({
            "action": "start",
            "input": {"valid": False}
        })
        assert result["status"] == "FAILED"


class TestCodeGeneration:
    """Test code generation from fixtures."""

    @pytest.mark.parametrize("fixture_name", [
        "simple_sequence.json",
        "choice_state.json",
        "parallel_execution.json",
        "map_iteration.json",
        "wait_states.json",
        "succeed_fail_states.json",
        "result_path_variations.json",
    ])
    def test_can_parse_and_generate(self, fixture_name):
        """Test that all fixtures can be parsed and code generated."""
        sm = parse_asl(FIXTURES_DIR / fixture_name)
        generator = CodeGenerator()
        config = generator._generate_config(sm)

        assert config["start_at"] is not None
        assert len(config["states"]) > 0
