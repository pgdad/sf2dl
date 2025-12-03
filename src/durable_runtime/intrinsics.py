"""Step Functions intrinsic functions implementation.

Implements all States.* intrinsic functions for use in Parameters,
ResultSelector, and other transformation contexts.
"""

from __future__ import annotations

import base64
import hashlib
import json
import random
import re
import uuid
from typing import Any

from durable_runtime.jsonpath import extract_path


def evaluate_intrinsic(
    expression: str, input_data: Any, context: dict[str, Any] | None = None
) -> Any:
    """Evaluate an intrinsic function expression.

    Args:
        expression: Intrinsic function call (e.g., "States.Format('Hello, {}', $.name)")
        input_data: Input data for JSONPath references
        context: Optional context object for $$ references

    Returns:
        Result of the intrinsic function
    """
    # Parse the function name and arguments
    match = re.match(r"States\.(\w+)\((.*)\)$", expression, re.DOTALL)
    if not match:
        raise ValueError(f"Invalid intrinsic function syntax: {expression}")

    func_name = match.group(1)
    args_str = match.group(2)

    # Parse arguments
    args = _parse_arguments(args_str, input_data, context)

    # Dispatch to function implementation
    func_map = {
        "Format": _states_format,
        "StringToJson": _states_string_to_json,
        "JsonToString": _states_json_to_string,
        "Array": _states_array,
        "ArrayPartition": _states_array_partition,
        "ArrayContains": _states_array_contains,
        "ArrayRange": _states_array_range,
        "ArrayGetItem": _states_array_get_item,
        "ArrayLength": _states_array_length,
        "ArrayUnique": _states_array_unique,
        "Base64Encode": _states_base64_encode,
        "Base64Decode": _states_base64_decode,
        "Hash": _states_hash,
        "JsonMerge": _states_json_merge,
        "MathRandom": _states_math_random,
        "MathAdd": _states_math_add,
        "StringSplit": _states_string_split,
        "UUID": _states_uuid,
    }

    if func_name not in func_map:
        raise ValueError(f"Unknown intrinsic function: States.{func_name}")

    return func_map[func_name](*args)


def _parse_arguments(
    args_str: str, input_data: Any, context: dict[str, Any] | None
) -> list[Any]:
    """Parse intrinsic function arguments.

    Args:
        args_str: Comma-separated arguments string
        input_data: Input data for JSONPath
        context: Context object for $$ references

    Returns:
        List of parsed argument values
    """
    if not args_str.strip():
        return []

    args = []
    current = ""
    depth = 0
    in_string = False
    escape_next = False

    for char in args_str:
        if escape_next:
            current += char
            escape_next = False
            continue

        if char == "\\":
            current += char
            escape_next = True
            continue

        if char == "'" and not in_string:
            in_string = True
            current += char
        elif char == "'" and in_string:
            in_string = False
            current += char
        elif char == "(" and not in_string:
            depth += 1
            current += char
        elif char == ")" and not in_string:
            depth -= 1
            current += char
        elif char == "," and depth == 0 and not in_string:
            args.append(_evaluate_argument(current.strip(), input_data, context))
            current = ""
        else:
            current += char

    if current.strip():
        args.append(_evaluate_argument(current.strip(), input_data, context))

    return args


def _evaluate_argument(
    arg: str, input_data: Any, context: dict[str, Any] | None
) -> Any:
    """Evaluate a single argument.

    Args:
        arg: Argument string
        input_data: Input data
        context: Context object

    Returns:
        Evaluated value
    """
    arg = arg.strip()

    # String literal
    if arg.startswith("'") and arg.endswith("'"):
        return arg[1:-1]

    # Numeric literal
    if re.match(r"^-?\d+(\.\d+)?$", arg):
        return float(arg) if "." in arg else int(arg)

    # Boolean
    if arg == "true":
        return True
    if arg == "false":
        return False

    # Null
    if arg == "null":
        return None

    # Context reference
    if arg.startswith("$$"):
        path = "$" + arg[2:]
        return extract_path(context or {}, path)

    # JSONPath reference
    if arg.startswith("$"):
        return extract_path(input_data, arg)

    # Nested intrinsic function
    if arg.startswith("States."):
        return evaluate_intrinsic(arg, input_data, context)

    # Try parsing as JSON
    try:
        return json.loads(arg)
    except json.JSONDecodeError:
        pass

    return arg


# Intrinsic function implementations


def _states_format(template: str, *args: Any) -> str:
    """States.Format - Format string with placeholders.

    Args:
        template: Format string with {} placeholders
        *args: Values to substitute

    Returns:
        Formatted string
    """
    result = template
    for arg in args:
        if isinstance(arg, (dict, list)):
            replacement = json.dumps(arg)
        else:
            replacement = str(arg)
        result = result.replace("{}", replacement, 1)
    return result


def _states_string_to_json(string: str) -> Any:
    """States.StringToJson - Parse JSON string.

    Args:
        string: JSON string to parse

    Returns:
        Parsed JSON value
    """
    return json.loads(string)


def _states_json_to_string(value: Any) -> str:
    """States.JsonToString - Convert value to JSON string.

    Args:
        value: Value to serialize

    Returns:
        JSON string
    """
    return json.dumps(value)


def _states_array(*args: Any) -> list[Any]:
    """States.Array - Create array from arguments.

    Args:
        *args: Values to include in array

    Returns:
        Array of values
    """
    return list(args)


def _states_array_partition(array: list[Any], chunk_size: int) -> list[list[Any]]:
    """States.ArrayPartition - Split array into chunks.

    Args:
        array: Array to partition
        chunk_size: Size of each chunk

    Returns:
        Array of arrays
    """
    if chunk_size <= 0:
        raise ValueError("Chunk size must be positive")
    return [array[i : i + chunk_size] for i in range(0, len(array), chunk_size)]


def _states_array_contains(array: list[Any], value: Any) -> bool:
    """States.ArrayContains - Check if array contains value.

    Args:
        array: Array to search
        value: Value to find

    Returns:
        True if found
    """
    return value in array


def _states_array_range(start: int, end: int, step: int = 1) -> list[int]:
    """States.ArrayRange - Create array of integers.

    Args:
        start: Start value (inclusive)
        end: End value (inclusive)
        step: Step size

    Returns:
        Array of integers
    """
    if step == 0:
        raise ValueError("Step cannot be zero")
    # Step Functions ArrayRange is inclusive of end
    if step > 0:
        return list(range(start, end + 1, step))
    else:
        return list(range(start, end - 1, step))


def _states_array_get_item(array: list[Any], index: int) -> Any:
    """States.ArrayGetItem - Get item at index.

    Args:
        array: Array to index
        index: Index (0-based)

    Returns:
        Value at index
    """
    return array[index]


def _states_array_length(array: list[Any]) -> int:
    """States.ArrayLength - Get array length.

    Args:
        array: Array to measure

    Returns:
        Length of array
    """
    return len(array)


def _states_array_unique(array: list[Any]) -> list[Any]:
    """States.ArrayUnique - Remove duplicates.

    Args:
        array: Array with potential duplicates

    Returns:
        Array with unique values (preserving order)
    """
    seen = set()
    result = []
    for item in array:
        # Convert to tuple for hashability if needed
        key = json.dumps(item, sort_keys=True) if isinstance(item, (dict, list)) else item
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _states_base64_encode(data: str) -> str:
    """States.Base64Encode - Encode string to base64.

    Args:
        data: String to encode

    Returns:
        Base64 encoded string
    """
    return base64.b64encode(data.encode("utf-8")).decode("utf-8")


def _states_base64_decode(data: str) -> str:
    """States.Base64Decode - Decode base64 string.

    Args:
        data: Base64 string to decode

    Returns:
        Decoded string
    """
    return base64.b64decode(data).decode("utf-8")


def _states_hash(data: Any, algorithm: str) -> str:
    """States.Hash - Hash data with algorithm.

    Args:
        data: Data to hash
        algorithm: Hash algorithm (MD5, SHA-1, SHA-256, SHA-384, SHA-512)

    Returns:
        Hex digest
    """
    if isinstance(data, (dict, list)):
        data_str = json.dumps(data, sort_keys=True)
    else:
        data_str = str(data)

    algorithm = algorithm.upper().replace("-", "")
    algo_map = {
        "MD5": hashlib.md5,
        "SHA1": hashlib.sha1,
        "SHA256": hashlib.sha256,
        "SHA384": hashlib.sha384,
        "SHA512": hashlib.sha512,
    }

    if algorithm not in algo_map:
        raise ValueError(f"Unsupported hash algorithm: {algorithm}")

    return algo_map[algorithm](data_str.encode("utf-8")).hexdigest()


def _states_json_merge(obj1: dict[str, Any], obj2: dict[str, Any]) -> dict[str, Any]:
    """States.JsonMerge - Shallow merge two objects.

    Args:
        obj1: First object
        obj2: Second object (takes precedence)

    Returns:
        Merged object
    """
    return {**obj1, **obj2}


def _states_math_random(start: int, end: int) -> int:
    """States.MathRandom - Random integer in range.

    Args:
        start: Minimum value (inclusive)
        end: Maximum value (inclusive)

    Returns:
        Random integer
    """
    return random.randint(start, end)


def _states_math_add(a: float | int, b: float | int) -> float | int:
    """States.MathAdd - Add two numbers.

    Args:
        a: First number
        b: Second number

    Returns:
        Sum
    """
    result = a + b
    # Return int if both inputs were int and result is whole
    if isinstance(a, int) and isinstance(b, int):
        return int(result)
    return result


def _states_string_split(string: str, delimiter: str) -> list[str]:
    """States.StringSplit - Split string by delimiter.

    Args:
        string: String to split
        delimiter: Delimiter

    Returns:
        Array of substrings
    """
    return string.split(delimiter)


def _states_uuid() -> str:
    """States.UUID - Generate random UUID.

    Returns:
        UUID string
    """
    return str(uuid.uuid4())
