"""JSONPath implementation for Step Functions data processing.

Handles InputPath, OutputPath, ResultPath, and Parameters processing.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from jsonpath_ng import parse as jsonpath_parse
from jsonpath_ng.exceptions import JsonPathParserError


def extract_path(data: Any, path: str | None) -> Any:
    """Extract data using JSONPath.

    Args:
        data: Input data
        path: JSONPath expression (e.g., "$.foo.bar") or None

    Returns:
        Extracted data, or original data if path is None

    Special cases:
        - None or "$": Return the entire input
        - "$.<path>": Extract from path
    """
    if path is None or path == "$":
        return data

    if data is None:
        return None

    try:
        expr = jsonpath_parse(path)
        matches = expr.find(data)
        if not matches:
            return None
        if len(matches) == 1:
            return matches[0].value
        return [m.value for m in matches]
    except JsonPathParserError as e:
        raise ValueError(f"Invalid JSONPath expression '{path}': {e}") from e


def set_path(data: Any, path: str | None, value: Any) -> Any:
    """Set a value at a JSONPath location.

    Args:
        data: Original data
        path: JSONPath expression for where to set value
        value: Value to set

    Returns:
        Updated data

    Special cases:
        - None: Replace entire data with value
        - "$": Replace entire data with value
        - "$.<path>": Set at path, merging with original
    """
    if path is None or path == "$":
        return value

    # Deep copy to avoid mutation
    result = copy.deepcopy(data) if data is not None else {}

    # Handle simple path like "$.foo" or "$.foo.bar"
    if path.startswith("$."):
        parts = path[2:].split(".")
        current = result

        # Navigate/create nested structure
        for i, part in enumerate(parts[:-1]):
            if part not in current or not isinstance(current[part], dict):
                current[part] = {}
            current = current[part]

        # Set the final value
        current[parts[-1]] = value

    return result


def apply_parameters(parameters: dict[str, Any], input_data: Any, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Apply Parameters transformation.

    Parameters can contain:
    - Static values
    - JSONPath expressions ending in ".$" that extract from input
    - Intrinsic function calls

    Args:
        parameters: Parameters definition
        input_data: Input data to extract from
        context: Optional context object (for $$ references)

    Returns:
        Transformed parameters
    """
    from durable_runtime.intrinsics import evaluate_intrinsic

    result = {}

    for key, value in parameters.items():
        if key.endswith(".$"):
            # JSONPath reference - strip .$ suffix from key
            actual_key = key[:-2]

            if isinstance(value, str):
                if value.startswith("$$"):
                    # Context reference
                    ctx_path = "$" + value[2:]
                    result[actual_key] = extract_path(context or {}, ctx_path)
                elif value.startswith("States."):
                    # Intrinsic function
                    result[actual_key] = evaluate_intrinsic(value, input_data, context)
                else:
                    # JSONPath from input
                    result[actual_key] = extract_path(input_data, value)
            else:
                result[actual_key] = value
        elif isinstance(value, dict):
            # Nested object - recurse
            result[key] = apply_parameters(value, input_data, context)
        elif isinstance(value, list):
            # List - process each element
            result[key] = [
                apply_parameters(item, input_data, context) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            # Static value
            result[key] = value

    return result


def apply_result_selector(
    result_selector: dict[str, Any], result: Any, context: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Apply ResultSelector transformation to task result.

    Args:
        result_selector: ResultSelector definition
        result: Task result
        context: Optional context object

    Returns:
        Transformed result
    """
    return apply_parameters(result_selector, result, context)


def process_state_input(
    raw_input: Any,
    input_path: str | None = None,
    parameters: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> Any:
    """Process input for a state.

    Applies InputPath then Parameters transformations.

    Args:
        raw_input: Raw input data
        input_path: Optional InputPath
        parameters: Optional Parameters
        context: Optional context object

    Returns:
        Processed input
    """
    # Apply InputPath first
    data = extract_path(raw_input, input_path)

    # Then apply Parameters if present
    if parameters:
        data = apply_parameters(parameters, data, context)

    return data


def process_state_output(
    raw_input: Any,
    result: Any,
    result_selector: dict[str, Any] | None = None,
    result_path: str | None = None,
    output_path: str | None = None,
    context: dict[str, Any] | None = None,
) -> Any:
    """Process output from a state.

    Applies ResultSelector, then ResultPath, then OutputPath.

    Args:
        raw_input: Original input to the state
        result: Result from the state
        result_selector: Optional ResultSelector
        result_path: Optional ResultPath
        output_path: Optional OutputPath
        context: Optional context object

    Returns:
        Processed output
    """
    # Apply ResultSelector to result
    if result_selector:
        result = apply_result_selector(result_selector, result, context)

    # Apply ResultPath - merge result into input
    if result_path == "$" or result_path is None:
        # Replace input with result
        output = result
    elif result_path == "null":
        # Discard result, keep input
        output = raw_input
    else:
        # Merge result at path
        output = set_path(raw_input, result_path, result)

    # Apply OutputPath
    output = extract_path(output, output_path)

    return output
