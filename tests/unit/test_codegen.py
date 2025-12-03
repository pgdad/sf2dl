"""Tests for code generation."""

import json
import tempfile
from pathlib import Path

import pytest

from sf2dl.parser import parse_asl
from sf2dl.codegen import CodeGenerator


FIXTURES_DIR = Path(__file__).parent.parent / "fixtures" / "step_functions"


class TestCodeGenerator:
    """Test code generation from ASL definitions."""

    def test_generate_simple_workflow(self):
        """Test generating code for a simple workflow."""
        definition = {
            "Comment": "Simple test workflow",
            "StartAt": "Start",
            "States": {
                "Start": {
                    "Type": "Pass",
                    "Result": {"test": True},
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()

        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            generator.generate(sm, output_dir)

            # Check files were created
            assert (output_dir / "handler.py").exists()
            assert (output_dir / "state_machine_config.json").exists()
            assert (output_dir / "requirements.txt").exists()

            # Check config content
            config = json.loads((output_dir / "state_machine_config.json").read_text())
            assert config["start_at"] == "Start"
            assert "Start" in config["states"]

    def test_generate_task_state(self):
        """Test generating Task state configuration."""
        definition = {
            "StartAt": "Task",
            "States": {
                "Task": {
                    "Type": "Task",
                    "Resource": "arn:aws:lambda:us-east-2:123456789:function:test",
                    "TimeoutSeconds": 30,
                    "Retry": [
                        {
                            "ErrorEquals": ["States.Timeout"],
                            "IntervalSeconds": 5,
                            "MaxAttempts": 2,
                            "BackoffRate": 1.5
                        }
                    ],
                    "Catch": [
                        {
                            "ErrorEquals": ["States.ALL"],
                            "Next": "ErrorHandler",
                            "ResultPath": "$.error"
                        }
                    ],
                    "End": True
                },
                "ErrorHandler": {
                    "Type": "Pass",
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)

        task = config["states"]["Task"]
        assert task["type"] == "task"
        assert task["resource"] == "arn:aws:lambda:us-east-2:123456789:function:test"
        assert task["timeout_seconds"] == 30
        assert len(task["retry"]) == 1
        assert len(task["catch"]) == 1

    def test_generate_choice_state(self):
        """Test generating Choice state configuration."""
        definition = {
            "StartAt": "Choice",
            "States": {
                "Choice": {
                    "Type": "Choice",
                    "Choices": [
                        {
                            "Variable": "$.type",
                            "StringEquals": "A",
                            "Next": "TypeA"
                        },
                        {
                            "Variable": "$.value",
                            "NumericGreaterThan": 100,
                            "Next": "HighValue"
                        },
                        {
                            "And": [
                                {"Variable": "$.x", "NumericGreaterThan": 0},
                                {"Variable": "$.y", "NumericGreaterThan": 0}
                            ],
                            "Next": "Positive"
                        }
                    ],
                    "Default": "Default"
                },
                "TypeA": {"Type": "Pass", "End": True},
                "HighValue": {"Type": "Pass", "End": True},
                "Positive": {"Type": "Pass", "End": True},
                "Default": {"Type": "Pass", "End": True}
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)

        choice = config["states"]["Choice"]
        assert choice["type"] == "choice"
        assert len(choice["choices"]) == 3
        assert choice["default"] == "Default"

    def test_generate_parallel_state(self):
        """Test generating Parallel state configuration."""
        definition = {
            "StartAt": "Parallel",
            "States": {
                "Parallel": {
                    "Type": "Parallel",
                    "Branches": [
                        {
                            "StartAt": "B1",
                            "States": {
                                "B1": {"Type": "Pass", "End": True}
                            }
                        },
                        {
                            "StartAt": "B2",
                            "States": {
                                "B2": {"Type": "Pass", "End": True}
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

        parallel = config["states"]["Parallel"]
        assert parallel["type"] == "parallel"
        assert len(parallel["branches"]) == 2
        assert parallel["branches"][0]["start_at"] == "B1"
        assert parallel["branches"][1]["start_at"] == "B2"

    def test_generate_map_state(self):
        """Test generating Map state configuration."""
        definition = {
            "StartAt": "Map",
            "States": {
                "Map": {
                    "Type": "Map",
                    "ItemsPath": "$.items",
                    "MaxConcurrency": 5,
                    "ItemSelector": {
                        "item.$": "$$.Map.Item.Value",
                        "index.$": "$$.Map.Item.Index"
                    },
                    "ItemProcessor": {
                        "StartAt": "Process",
                        "States": {
                            "Process": {"Type": "Pass", "End": True}
                        }
                    },
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)

        map_state = config["states"]["Map"]
        assert map_state["type"] == "map"
        assert map_state["items_path"] == "$.items"
        assert map_state["max_concurrency"] == 5
        assert "item_processor" in map_state
        assert map_state["item_processor"]["start_at"] == "Process"

    def test_generate_wait_state(self):
        """Test generating Wait state configuration."""
        definition = {
            "StartAt": "Wait1",
            "States": {
                "Wait1": {
                    "Type": "Wait",
                    "Seconds": 10,
                    "Next": "Wait2"
                },
                "Wait2": {
                    "Type": "Wait",
                    "SecondsPath": "$.delay",
                    "Next": "Wait3"
                },
                "Wait3": {
                    "Type": "Wait",
                    "Timestamp": "2025-01-01T00:00:00Z",
                    "Next": "Wait4"
                },
                "Wait4": {
                    "Type": "Wait",
                    "TimestampPath": "$.scheduledTime",
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)

        assert config["states"]["Wait1"]["seconds"] == 10
        assert config["states"]["Wait2"]["seconds_path"] == "$.delay"
        assert config["states"]["Wait3"]["timestamp"] == "2025-01-01T00:00:00Z"
        assert config["states"]["Wait4"]["timestamp_path"] == "$.scheduledTime"

    def test_generate_fail_state(self):
        """Test generating Fail state configuration."""
        definition = {
            "StartAt": "Fail",
            "States": {
                "Fail": {
                    "Type": "Fail",
                    "Error": "CustomError",
                    "Cause": "Something went wrong"
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)

        fail = config["states"]["Fail"]
        assert fail["type"] == "fail"
        assert fail["error"] == "CustomError"
        assert fail["cause"] == "Something went wrong"

    def test_generate_data_flow_fields(self):
        """Test generating data flow fields (InputPath, OutputPath, etc.)."""
        definition = {
            "StartAt": "Transform",
            "States": {
                "Transform": {
                    "Type": "Pass",
                    "InputPath": "$.input",
                    "Parameters": {
                        "key.$": "$.value",
                        "static": "value"
                    },
                    "ResultSelector": {
                        "selected.$": "$.result"
                    },
                    "ResultPath": "$.output",
                    "OutputPath": "$.final",
                    "Result": {"data": True},
                    "End": True
                }
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()
        config = generator._generate_config(sm)

        state = config["states"]["Transform"]
        assert state["input_path"] == "$.input"
        assert state["parameters"] == {"key.$": "$.value", "static": "value"}
        assert state["result_selector"] == {"selected.$": "$.result"}
        assert state["result_path"] == "$.output"
        assert state["output_path"] == "$.final"
        assert state["result"] == {"data": True}

    @pytest.mark.parametrize("fixture_name", [
        "simple_sequence.json",
        "choice_state.json",
        "parallel_execution.json",
        "map_iteration.json",
        "error_handling.json",
        "wait_states.json",
        "data_transformation.json",
        "nested_parallel_map.json",
        "succeed_fail_states.json",
        "task_with_sdk.json",
        "result_path_variations.json",
    ])
    def test_generate_from_fixtures(self, fixture_name):
        """Test code generation for all fixture files."""
        sm = parse_asl(FIXTURES_DIR / fixture_name)
        generator = CodeGenerator()

        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            generator.generate(sm, output_dir)

            # Verify files exist
            assert (output_dir / "handler.py").exists()
            assert (output_dir / "state_machine_config.json").exists()

            # Verify config is valid JSON
            config = json.loads((output_dir / "state_machine_config.json").read_text())
            assert "start_at" in config
            assert "states" in config
            assert len(config["states"]) > 0

            # Verify handler is valid Python (syntax check)
            handler_code = (output_dir / "handler.py").read_text()
            compile(handler_code, "handler.py", "exec")

    def test_handler_template_content(self):
        """Test that generated handler has expected structure."""
        definition = {
            "StartAt": "Start",
            "States": {
                "Start": {"Type": "Pass", "End": True}
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()

        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            generator.generate(sm, output_dir)

            handler_code = (output_dir / "handler.py").read_text()

            # Check for expected imports and structure (SDK-style)
            assert "from durable_runtime import" in handler_code
            assert "durable_execution" in handler_code
            assert "durable_step" in handler_code
            assert "DurableContext" in handler_code
            assert "def handler(event" in handler_code
            assert "@durable_execution" in handler_code

    def test_legacy_handler_template_content(self):
        """Test that legacy handler has expected structure."""
        definition = {
            "StartAt": "Start",
            "States": {
                "Start": {"Type": "Pass", "End": True}
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator(use_sdk_style=False)

        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            generator.generate(sm, output_dir)

            handler_code = (output_dir / "handler.py").read_text()

            # Check for expected imports and structure (legacy style)
            assert "from durable_runtime" in handler_code
            assert "DurableExecutor" in handler_code
            assert "S3StateStore" in handler_code
            assert "STATE_MACHINE" in handler_code
            assert "def handler(event" in handler_code

    def test_requirements_content(self):
        """Test that requirements.txt has expected dependencies."""
        definition = {
            "StartAt": "Start",
            "States": {
                "Start": {"Type": "Pass", "End": True}
            }
        }

        sm = parse_asl(definition)
        generator = CodeGenerator()

        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            generator.generate(sm, output_dir)

            requirements = (output_dir / "requirements.txt").read_text()

            assert "boto3" in requirements
            assert "jsonpath-ng" in requirements
