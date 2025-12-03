"""Tests for the ASL parser."""

import json
import pytest
from pathlib import Path

from sf2dl.parser.asl_parser import parse_asl, StateType
from sf2dl.parser.validators import validate_state_machine


FIXTURES_DIR = Path(__file__).parent.parent / "fixtures" / "step_functions"


class TestParser:
    """Test ASL parsing."""

    def test_parse_simple_sequence(self):
        """Test parsing a simple sequential workflow."""
        state_machine = parse_asl(FIXTURES_DIR / "simple_sequence.json")

        assert state_machine.start_at == "GetUser"
        assert state_machine.comment == "A simple sequential workflow"
        assert len(state_machine.states) == 6

    def test_parse_task_state(self):
        """Test parsing Task state."""
        state_machine = parse_asl(FIXTURES_DIR / "simple_sequence.json")

        get_user = state_machine.states["GetUser"]
        assert get_user.state_type == StateType.TASK
        assert get_user.resource == "arn:aws:lambda:us-east-2:123456789012:function:get-user"
        assert get_user.next_state == "ProcessUser"

    def test_parse_pass_state(self):
        """Test parsing Pass state."""
        state_machine = parse_asl(FIXTURES_DIR / "simple_sequence.json")

        process_user = state_machine.states["ProcessUser"]
        assert process_user.state_type == StateType.PASS
        assert process_user.parameters is not None
        assert "userId.$" in process_user.parameters

    def test_parse_choice_state(self):
        """Test parsing Choice state."""
        state_machine = parse_asl(FIXTURES_DIR / "simple_sequence.json")

        check_status = state_machine.states["CheckStatus"]
        assert check_status.state_type == StateType.CHOICE
        assert len(check_status.choices) == 2
        assert check_status.default == "UnknownStatus"

    def test_parse_fail_state(self):
        """Test parsing Fail state."""
        state_machine = parse_asl(FIXTURES_DIR / "simple_sequence.json")

        unknown = state_machine.states["UnknownStatus"]
        assert unknown.state_type == StateType.FAIL
        assert unknown.error == "UnknownUserStatus"
        assert unknown.cause == "User status is not recognized"

    def test_parse_from_dict(self):
        """Test parsing from dictionary."""
        definition = {
            "StartAt": "Start",
            "States": {
                "Start": {
                    "Type": "Pass",
                    "End": True,
                }
            }
        }

        state_machine = parse_asl(definition)
        assert state_machine.start_at == "Start"
        assert len(state_machine.states) == 1

    def test_parse_from_json_string(self):
        """Test parsing from JSON string."""
        definition = json.dumps({
            "StartAt": "Start",
            "States": {
                "Start": {
                    "Type": "Succeed",
                }
            }
        })

        state_machine = parse_asl(definition)
        assert state_machine.start_at == "Start"


class TestValidator:
    """Test ASL validation."""

    def test_validate_valid_workflow(self):
        """Test validation of valid workflow."""
        state_machine = parse_asl(FIXTURES_DIR / "simple_sequence.json")
        result = validate_state_machine(state_machine)

        assert result.valid
        assert len(result.errors) == 0

    def test_validate_invalid_start_at(self):
        """Test validation catches invalid StartAt."""
        definition = {
            "StartAt": "NonExistent",
            "States": {
                "Start": {
                    "Type": "Pass",
                    "End": True,
                }
            }
        }

        state_machine = parse_asl(definition)
        result = validate_state_machine(state_machine)

        assert not result.valid
        assert any("StartAt" in e.path for e in result.errors)

    def test_validate_invalid_next(self):
        """Test validation catches invalid Next reference."""
        definition = {
            "StartAt": "Start",
            "States": {
                "Start": {
                    "Type": "Pass",
                    "Next": "NonExistent",
                }
            }
        }

        state_machine = parse_asl(definition)
        result = validate_state_machine(state_machine)

        assert not result.valid
        assert any("Next" in e.path for e in result.errors)

    def test_validate_missing_terminal(self):
        """Test validation catches missing terminal condition."""
        definition = {
            "StartAt": "Start",
            "States": {
                "Start": {
                    "Type": "Pass",
                    # Missing both End and Next
                }
            }
        }

        state_machine = parse_asl(definition)
        result = validate_state_machine(state_machine)

        assert not result.valid

    def test_validate_task_without_resource(self):
        """Test validation catches Task without Resource."""
        definition = {
            "StartAt": "Start",
            "States": {
                "Start": {
                    "Type": "Task",
                    # Missing Resource
                    "End": True,
                }
            }
        }

        state_machine = parse_asl(definition)
        result = validate_state_machine(state_machine)

        assert not result.valid
        assert any("Resource" in e.message for e in result.errors)

    def test_validate_unreachable_state_warning(self):
        """Test validation warns about unreachable states."""
        definition = {
            "StartAt": "Start",
            "States": {
                "Start": {
                    "Type": "Pass",
                    "End": True,
                },
                "Unreachable": {
                    "Type": "Pass",
                    "End": True,
                }
            }
        }

        state_machine = parse_asl(definition)
        result = validate_state_machine(state_machine)

        # Valid but with warnings
        assert result.valid
        assert len(result.warnings) > 0
        assert any("unreachable" in w.message.lower() for w in result.warnings)
