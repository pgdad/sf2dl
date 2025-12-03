"""Comprehensive tests for Step Functions intrinsic functions."""

import json
import pytest

from durable_runtime.intrinsics import evaluate_intrinsic


class TestStatesFormat:
    """Test States.Format intrinsic function."""

    def test_simple_format(self):
        """Test basic string formatting."""
        result = evaluate_intrinsic("States.Format('Hello, {}!', 'World')", {})
        assert result == "Hello, World!"

    def test_multiple_placeholders(self):
        """Test multiple placeholders."""
        result = evaluate_intrinsic(
            "States.Format('{} + {} = {}', 1, 2, 3)", {}
        )
        assert result == "1 + 2 = 3"

    def test_format_with_jsonpath(self):
        """Test formatting with JSONPath references."""
        result = evaluate_intrinsic(
            "States.Format('User {} is {} years old', $.name, $.age)",
            {"name": "Alice", "age": 30}
        )
        assert result == "User Alice is 30 years old"

    def test_format_with_objects(self):
        """Test formatting objects (should be JSON serialized)."""
        result = evaluate_intrinsic(
            "States.Format('Data: {}', $.data)",
            {"data": {"key": "value"}}
        )
        assert "key" in result
        assert "value" in result


class TestStatesStringJson:
    """Test States.StringToJson and States.JsonToString."""

    def test_string_to_json_object(self):
        """Test parsing JSON object string."""
        result = evaluate_intrinsic(
            'States.StringToJson(\'{"name": "test", "value": 42}\')', {}
        )
        assert result == {"name": "test", "value": 42}

    def test_string_to_json_array(self):
        """Test parsing JSON array string."""
        result = evaluate_intrinsic(
            "States.StringToJson('[1, 2, 3]')", {}
        )
        assert result == [1, 2, 3]

    def test_json_to_string(self):
        """Test converting value to JSON string."""
        result = evaluate_intrinsic(
            "States.JsonToString($.data)",
            {"data": {"nested": {"value": True}}}
        )
        parsed = json.loads(result)
        assert parsed == {"nested": {"value": True}}


class TestStatesArray:
    """Test States.Array* intrinsic functions."""

    def test_array_create(self):
        """Test creating array from arguments."""
        result = evaluate_intrinsic("States.Array(1, 2, 3)", {})
        assert result == [1, 2, 3]

    def test_array_with_jsonpath(self):
        """Test creating array with JSONPath values."""
        result = evaluate_intrinsic(
            "States.Array($.a, $.b, $.c)",
            {"a": "x", "b": "y", "c": "z"}
        )
        assert result == ["x", "y", "z"]

    def test_array_partition(self):
        """Test partitioning array into chunks."""
        result = evaluate_intrinsic(
            "States.ArrayPartition($.items, 3)",
            {"items": [1, 2, 3, 4, 5, 6, 7, 8]}
        )
        assert result == [[1, 2, 3], [4, 5, 6], [7, 8]]

    def test_array_partition_exact(self):
        """Test partitioning with exact chunk size."""
        result = evaluate_intrinsic(
            "States.ArrayPartition($.items, 2)",
            {"items": [1, 2, 3, 4]}
        )
        assert result == [[1, 2], [3, 4]]

    def test_array_contains_true(self):
        """Test ArrayContains when item exists."""
        result = evaluate_intrinsic(
            "States.ArrayContains($.items, 'target')",
            {"items": ["a", "target", "b"]}
        )
        assert result is True

    def test_array_contains_false(self):
        """Test ArrayContains when item doesn't exist."""
        result = evaluate_intrinsic(
            "States.ArrayContains($.items, 'missing')",
            {"items": ["a", "b", "c"]}
        )
        assert result is False

    def test_array_range_positive(self):
        """Test ArrayRange with positive step."""
        result = evaluate_intrinsic("States.ArrayRange(1, 5, 1)", {})
        assert result == [1, 2, 3, 4, 5]

    def test_array_range_step(self):
        """Test ArrayRange with custom step."""
        result = evaluate_intrinsic("States.ArrayRange(0, 10, 2)", {})
        assert result == [0, 2, 4, 6, 8, 10]

    def test_array_get_item(self):
        """Test getting item by index."""
        result = evaluate_intrinsic(
            "States.ArrayGetItem($.items, 1)",
            {"items": ["a", "b", "c"]}
        )
        assert result == "b"

    def test_array_length(self):
        """Test getting array length."""
        result = evaluate_intrinsic(
            "States.ArrayLength($.items)",
            {"items": [1, 2, 3, 4, 5]}
        )
        assert result == 5

    def test_array_unique(self):
        """Test removing duplicates."""
        result = evaluate_intrinsic(
            "States.ArrayUnique($.items)",
            {"items": [1, 2, 2, 3, 1, 4, 3]}
        )
        assert result == [1, 2, 3, 4]

    def test_array_unique_preserves_order(self):
        """Test that ArrayUnique preserves first occurrence order."""
        result = evaluate_intrinsic(
            "States.ArrayUnique($.items)",
            {"items": ["c", "a", "b", "a", "c"]}
        )
        assert result == ["c", "a", "b"]


class TestStatesBase64:
    """Test States.Base64Encode and States.Base64Decode."""

    def test_encode_simple(self):
        """Test encoding simple string."""
        result = evaluate_intrinsic("States.Base64Encode('Hello, World!')", {})
        assert result == "SGVsbG8sIFdvcmxkIQ=="

    def test_decode_simple(self):
        """Test decoding base64 string."""
        result = evaluate_intrinsic("States.Base64Decode('SGVsbG8sIFdvcmxkIQ==')", {})
        assert result == "Hello, World!"

    def test_roundtrip(self):
        """Test encode then decode returns original."""
        original = "Test string with special chars: émojis 🎉"
        encoded = evaluate_intrinsic(f"States.Base64Encode('{original}')", {})
        decoded = evaluate_intrinsic(f"States.Base64Decode('{encoded}')", {})
        assert decoded == original


class TestStatesHash:
    """Test States.Hash intrinsic function."""

    def test_hash_md5(self):
        """Test MD5 hashing."""
        result = evaluate_intrinsic("States.Hash('test', 'MD5')", {})
        assert len(result) == 32
        assert result == "098f6bcd4621d373cade4e832627b4f6"

    def test_hash_sha1(self):
        """Test SHA-1 hashing."""
        result = evaluate_intrinsic("States.Hash('test', 'SHA-1')", {})
        assert len(result) == 40

    def test_hash_sha256(self):
        """Test SHA-256 hashing."""
        result = evaluate_intrinsic("States.Hash('test', 'SHA-256')", {})
        assert len(result) == 64

    def test_hash_sha384(self):
        """Test SHA-384 hashing."""
        result = evaluate_intrinsic("States.Hash('test', 'SHA-384')", {})
        assert len(result) == 96

    def test_hash_sha512(self):
        """Test SHA-512 hashing."""
        result = evaluate_intrinsic("States.Hash('test', 'SHA-512')", {})
        assert len(result) == 128

    def test_hash_object(self):
        """Test hashing JSON object."""
        result = evaluate_intrinsic(
            "States.Hash($.data, 'SHA-256')",
            {"data": {"key": "value"}}
        )
        assert len(result) == 64


class TestStatesJsonMerge:
    """Test States.JsonMerge intrinsic function."""

    def test_merge_simple(self):
        """Test merging two simple objects."""
        result = evaluate_intrinsic(
            "States.JsonMerge($.a, $.b)",
            {"a": {"x": 1}, "b": {"y": 2}}
        )
        assert result == {"x": 1, "y": 2}

    def test_merge_override(self):
        """Test that second object overrides first."""
        result = evaluate_intrinsic(
            "States.JsonMerge($.a, $.b)",
            {"a": {"x": 1, "y": 1}, "b": {"y": 2, "z": 3}}
        )
        assert result == {"x": 1, "y": 2, "z": 3}


class TestStatesMath:
    """Test States.Math* intrinsic functions."""

    def test_math_add_integers(self):
        """Test adding integers."""
        result = evaluate_intrinsic("States.MathAdd(10, 5)", {})
        assert result == 15
        assert isinstance(result, int)

    def test_math_add_floats(self):
        """Test adding floats."""
        result = evaluate_intrinsic("States.MathAdd(10.5, 5.5)", {})
        assert result == 16.0

    def test_math_add_negative(self):
        """Test adding negative numbers."""
        result = evaluate_intrinsic("States.MathAdd(10, -3)", {})
        assert result == 7

    def test_math_add_with_jsonpath(self):
        """Test adding JSONPath values."""
        result = evaluate_intrinsic(
            "States.MathAdd($.a, $.b)",
            {"a": 100, "b": 50}
        )
        assert result == 150

    def test_math_random_range(self):
        """Test random number is within range."""
        for _ in range(100):
            result = evaluate_intrinsic("States.MathRandom(1, 10)", {})
            assert 1 <= result <= 10

    def test_math_random_single_value(self):
        """Test random with same min and max."""
        result = evaluate_intrinsic("States.MathRandom(5, 5)", {})
        assert result == 5


class TestStatesString:
    """Test States.String* intrinsic functions."""

    def test_string_split_comma(self):
        """Test splitting by comma."""
        result = evaluate_intrinsic("States.StringSplit('a,b,c,d', ',')", {})
        assert result == ["a", "b", "c", "d"]

    def test_string_split_space(self):
        """Test splitting by space."""
        result = evaluate_intrinsic("States.StringSplit('hello world test', ' ')", {})
        assert result == ["hello", "world", "test"]

    def test_string_split_multi_char(self):
        """Test splitting by multi-character delimiter."""
        result = evaluate_intrinsic("States.StringSplit('a::b::c', '::')", {})
        assert result == ["a", "b", "c"]


class TestStatesUUID:
    """Test States.UUID intrinsic function."""

    def test_uuid_format(self):
        """Test UUID format is correct."""
        result = evaluate_intrinsic("States.UUID()", {})
        assert len(result) == 36
        parts = result.split("-")
        assert len(parts) == 5
        assert len(parts[0]) == 8
        assert len(parts[1]) == 4
        assert len(parts[2]) == 4
        assert len(parts[3]) == 4
        assert len(parts[4]) == 12

    def test_uuid_unique(self):
        """Test UUIDs are unique."""
        uuids = [evaluate_intrinsic("States.UUID()", {}) for _ in range(100)]
        assert len(set(uuids)) == 100


class TestNestedIntrinsics:
    """Test nested intrinsic function calls."""

    def test_format_with_array_length(self):
        """Test Format with ArrayLength result."""
        result = evaluate_intrinsic(
            "States.Format('Array has {} items', States.ArrayLength($.items))",
            {"items": [1, 2, 3]}
        )
        assert result == "Array has 3 items"

    def test_format_with_uuid(self):
        """Test Format with UUID."""
        result = evaluate_intrinsic(
            "States.Format('ID: {}', States.UUID())",
            {}
        )
        assert result.startswith("ID: ")
        assert len(result) == 4 + 36  # "ID: " + UUID

    def test_array_with_math_add(self):
        """Test Array with MathAdd results."""
        result = evaluate_intrinsic(
            "States.Array(States.MathAdd(1, 1), States.MathAdd(2, 2), States.MathAdd(3, 3))",
            {}
        )
        assert result == [2, 4, 6]


class TestContextReferences:
    """Test $$ context references."""

    def test_context_execution_id(self):
        """Test accessing execution context."""
        result = evaluate_intrinsic(
            "States.Format('Execution: {}', $$.Execution.Id)",
            {},
            {"Execution": {"Id": "exec-123"}}
        )
        assert result == "Execution: exec-123"

    def test_context_state_name(self):
        """Test accessing state context."""
        result = evaluate_intrinsic(
            "States.Format('State: {}', $$.State.Name)",
            {},
            {"State": {"Name": "ProcessData"}}
        )
        assert result == "State: ProcessData"


class TestErrorHandling:
    """Test error handling in intrinsic functions."""

    def test_invalid_function(self):
        """Test error on invalid function name."""
        with pytest.raises(ValueError, match="Unknown intrinsic function"):
            evaluate_intrinsic("States.InvalidFunction()", {})

    def test_invalid_syntax(self):
        """Test error on invalid syntax."""
        with pytest.raises(ValueError, match="Invalid intrinsic function syntax"):
            evaluate_intrinsic("NotStates.Format('test')", {})

    def test_array_partition_zero_size(self):
        """Test error on zero chunk size."""
        with pytest.raises(ValueError, match="Chunk size must be positive"):
            evaluate_intrinsic(
                "States.ArrayPartition($.items, 0)",
                {"items": [1, 2, 3]}
            )

    def test_invalid_hash_algorithm(self):
        """Test error on unsupported hash algorithm."""
        with pytest.raises(ValueError, match="Unsupported hash algorithm"):
            evaluate_intrinsic("States.Hash('test', 'INVALID')", {})
