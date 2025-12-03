"""Tests for the durable runtime."""

import json
import pytest

from durable_runtime.jsonpath import (
    extract_path,
    set_path,
    apply_parameters,
    process_state_input,
    process_state_output,
)
from durable_runtime.intrinsics import evaluate_intrinsic
from durable_runtime.states.choice import evaluate_choice_rules


class TestJSONPath:
    """Test JSONPath operations."""

    def test_extract_path_root(self):
        """Test extracting root."""
        data = {"foo": "bar"}
        assert extract_path(data, "$") == data
        assert extract_path(data, None) == data

    def test_extract_path_simple(self):
        """Test simple path extraction."""
        data = {"foo": {"bar": "baz"}}
        assert extract_path(data, "$.foo") == {"bar": "baz"}
        assert extract_path(data, "$.foo.bar") == "baz"

    def test_extract_path_missing(self):
        """Test extraction of missing path."""
        data = {"foo": "bar"}
        assert extract_path(data, "$.missing") is None

    def test_set_path_root(self):
        """Test setting at root."""
        data = {"foo": "bar"}
        result = set_path(data, "$", {"new": "data"})
        assert result == {"new": "data"}

    def test_set_path_nested(self):
        """Test setting nested path."""
        data = {"existing": "value"}
        result = set_path(data, "$.new.nested", "value")
        assert result == {"existing": "value", "new": {"nested": "value"}}

    def test_apply_parameters_static(self):
        """Test static parameter values."""
        params = {"key": "static_value", "number": 42}
        result = apply_parameters(params, {})
        assert result == params

    def test_apply_parameters_jsonpath(self):
        """Test JSONPath parameter values."""
        params = {"extracted.$": "$.source.value"}
        input_data = {"source": {"value": "extracted_data"}}
        result = apply_parameters(params, input_data)
        assert result == {"extracted": "extracted_data"}

    def test_process_state_input(self):
        """Test complete input processing."""
        raw_input = {"data": {"value": 123}, "extra": "ignored"}
        input_path = "$.data"
        parameters = {"val.$": "$.value", "static": "added"}

        result = process_state_input(raw_input, input_path, parameters)
        assert result == {"val": 123, "static": "added"}

    def test_process_state_output(self):
        """Test complete output processing."""
        raw_input = {"original": "data"}
        result = {"task_result": "value"}
        result_path = "$.result"

        output = process_state_output(raw_input, result, result_path=result_path)
        assert output == {"original": "data", "result": {"task_result": "value"}}


class TestIntrinsics:
    """Test intrinsic functions."""

    def test_format(self):
        """Test States.Format."""
        result = evaluate_intrinsic("States.Format('Hello, {}!', 'World')", {})
        assert result == "Hello, World!"

    def test_format_with_path(self):
        """Test States.Format with JSONPath."""
        result = evaluate_intrinsic("States.Format('User: {}', $.name)", {"name": "Alice"})
        assert result == "User: Alice"

    def test_string_to_json(self):
        """Test States.StringToJson."""
        result = evaluate_intrinsic('States.StringToJson(\'{"key": "value"}\')', {})
        assert result == {"key": "value"}

    def test_json_to_string(self):
        """Test States.JsonToString."""
        result = evaluate_intrinsic("States.JsonToString($.data)", {"data": {"key": "value"}})
        assert json.loads(result) == {"key": "value"}

    def test_array(self):
        """Test States.Array."""
        result = evaluate_intrinsic("States.Array(1, 2, 3)", {})
        assert result == [1, 2, 3]

    def test_array_length(self):
        """Test States.ArrayLength."""
        result = evaluate_intrinsic("States.ArrayLength($.items)", {"items": [1, 2, 3, 4, 5]})
        assert result == 5

    def test_array_partition(self):
        """Test States.ArrayPartition."""
        result = evaluate_intrinsic("States.ArrayPartition($.items, 2)", {"items": [1, 2, 3, 4, 5]})
        assert result == [[1, 2], [3, 4], [5]]

    def test_array_contains(self):
        """Test States.ArrayContains."""
        result = evaluate_intrinsic("States.ArrayContains($.items, 3)", {"items": [1, 2, 3]})
        assert result is True

        result = evaluate_intrinsic("States.ArrayContains($.items, 5)", {"items": [1, 2, 3]})
        assert result is False

    def test_base64_encode_decode(self):
        """Test States.Base64Encode and Base64Decode."""
        encoded = evaluate_intrinsic("States.Base64Encode('Hello')", {})
        decoded = evaluate_intrinsic(f"States.Base64Decode('{encoded}')", {})
        assert decoded == "Hello"

    def test_hash(self):
        """Test States.Hash."""
        result = evaluate_intrinsic("States.Hash('test', 'SHA-256')", {})
        assert len(result) == 64  # SHA-256 produces 64 hex chars

    def test_math_add(self):
        """Test States.MathAdd."""
        result = evaluate_intrinsic("States.MathAdd(10, 5)", {})
        assert result == 15

    def test_math_random(self):
        """Test States.MathRandom."""
        result = evaluate_intrinsic("States.MathRandom(1, 10)", {})
        assert 1 <= result <= 10

    def test_string_split(self):
        """Test States.StringSplit."""
        result = evaluate_intrinsic("States.StringSplit('a,b,c', ',')", {})
        assert result == ["a", "b", "c"]

    def test_uuid(self):
        """Test States.UUID."""
        result = evaluate_intrinsic("States.UUID()", {})
        assert len(result) == 36  # UUID format: 8-4-4-4-12

    def test_json_merge(self):
        """Test States.JsonMerge."""
        input_data = {"a": {"x": 1}, "b": {"y": 2}}
        result = evaluate_intrinsic("States.JsonMerge($.a, $.b)", input_data)
        assert result == {"x": 1, "y": 2}


class TestChoiceRules:
    """Test choice rule evaluation."""

    def test_string_equals(self):
        """Test StringEquals comparison."""
        rules = [{"variable": "$.status", "string_equals": "active", "next": "Active"}]
        result = evaluate_choice_rules(rules, "Default", {"status": "active"})
        assert result == "Active"

    def test_string_equals_no_match(self):
        """Test StringEquals with no match goes to default."""
        rules = [{"variable": "$.status", "string_equals": "active", "next": "Active"}]
        result = evaluate_choice_rules(rules, "Default", {"status": "inactive"})
        assert result == "Default"

    def test_numeric_greater_than(self):
        """Test NumericGreaterThan comparison."""
        rules = [{"variable": "$.age", "numeric_greater_than": 18, "next": "Adult"}]
        result = evaluate_choice_rules(rules, "Minor", {"age": 25})
        assert result == "Adult"

        result = evaluate_choice_rules(rules, "Minor", {"age": 15})
        assert result == "Minor"

    def test_boolean_equals(self):
        """Test BooleanEquals comparison."""
        rules = [{"variable": "$.isActive", "boolean_equals": True, "next": "Active"}]
        result = evaluate_choice_rules(rules, "Inactive", {"isActive": True})
        assert result == "Active"

    def test_is_null(self):
        """Test IsNull comparison."""
        rules = [{"variable": "$.value", "is_null": True, "next": "Null"}]
        result = evaluate_choice_rules(rules, "NotNull", {"value": None})
        assert result == "Null"

        result = evaluate_choice_rules(rules, "NotNull", {"value": "something"})
        assert result == "NotNull"

    def test_is_present(self):
        """Test IsPresent comparison."""
        rules = [{"variable": "$.value", "is_present": True, "next": "Present"}]
        result = evaluate_choice_rules(rules, "Missing", {"value": "something"})
        assert result == "Present"

        result = evaluate_choice_rules(rules, "Missing", {})
        assert result == "Missing"

    def test_and_rule(self):
        """Test And combination."""
        rules = [{
            "and": [
                {"variable": "$.age", "numeric_greater_than_equals": 18},
                {"variable": "$.hasLicense", "boolean_equals": True},
            ],
            "next": "CanDrive"
        }]

        result = evaluate_choice_rules(rules, "CannotDrive", {"age": 25, "hasLicense": True})
        assert result == "CanDrive"

        result = evaluate_choice_rules(rules, "CannotDrive", {"age": 25, "hasLicense": False})
        assert result == "CannotDrive"

    def test_or_rule(self):
        """Test Or combination."""
        rules = [{
            "or": [
                {"variable": "$.role", "string_equals": "admin"},
                {"variable": "$.role", "string_equals": "superuser"},
            ],
            "next": "Elevated"
        }]

        result = evaluate_choice_rules(rules, "Normal", {"role": "admin"})
        assert result == "Elevated"

        result = evaluate_choice_rules(rules, "Normal", {"role": "user"})
        assert result == "Normal"

    def test_not_rule(self):
        """Test Not combination."""
        rules = [{
            "not": {"variable": "$.status", "string_equals": "blocked"},
            "next": "Allowed"
        }]

        result = evaluate_choice_rules(rules, "Blocked", {"status": "active"})
        assert result == "Allowed"

        result = evaluate_choice_rules(rules, "Blocked", {"status": "blocked"})
        assert result == "Blocked"

    def test_string_matches(self):
        """Test StringMatches with wildcards."""
        rules = [{"variable": "$.filename", "string_matches": "*.txt", "next": "TextFile"}]

        result = evaluate_choice_rules(rules, "Other", {"filename": "document.txt"})
        assert result == "TextFile"

        result = evaluate_choice_rules(rules, "Other", {"filename": "image.png"})
        assert result == "Other"

    def test_multiple_rules_first_match(self):
        """Test that first matching rule wins."""
        rules = [
            {"variable": "$.value", "numeric_greater_than": 100, "next": "High"},
            {"variable": "$.value", "numeric_greater_than": 50, "next": "Medium"},
            {"variable": "$.value", "numeric_greater_than": 0, "next": "Low"},
        ]

        result = evaluate_choice_rules(rules, "Zero", {"value": 75})
        assert result == "Medium"  # First matching rule
