"""Choice state evaluation logic.

Implements Step Functions choice rule evaluation.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from durable_runtime.jsonpath import extract_path


def evaluate_choice_rules(
    choices: list[dict[str, Any]],
    default: str | None,
    input_data: Any,
) -> str | None:
    """Evaluate choice rules and return the next state.

    Args:
        choices: List of choice rules
        default: Default state if no rules match
        input_data: Input data for evaluation

    Returns:
        Name of next state, or None if no match and no default
    """
    for choice in choices:
        if _evaluate_rule(choice, input_data):
            return choice.get("next")

    return default


def _evaluate_rule(rule: dict[str, Any], input_data: Any) -> bool:
    """Evaluate a single choice rule.

    Args:
        rule: Choice rule definition
        input_data: Input data for evaluation

    Returns:
        True if rule matches
    """
    # Handle Boolean combinators
    if "and" in rule:
        return all(_evaluate_rule(r, input_data) for r in rule["and"])

    if "or" in rule:
        return any(_evaluate_rule(r, input_data) for r in rule["or"])

    if "not" in rule:
        return not _evaluate_rule(rule["not"], input_data)

    # Get variable value
    variable_path = rule.get("variable")
    if not variable_path:
        return False

    value = extract_path(input_data, variable_path)

    # Find and evaluate comparison
    comparison_operators = {
        # String comparisons
        "string_equals": lambda v, c: isinstance(v, str) and v == c,
        "string_equals_path": lambda v, c: isinstance(v, str) and v == extract_path(input_data, c),
        "string_less_than": lambda v, c: isinstance(v, str) and v < c,
        "string_less_than_path": lambda v, c: isinstance(v, str) and v < extract_path(input_data, c),
        "string_greater_than": lambda v, c: isinstance(v, str) and v > c,
        "string_greater_than_path": lambda v, c: isinstance(v, str) and v > extract_path(input_data, c),
        "string_less_than_equals": lambda v, c: isinstance(v, str) and v <= c,
        "string_less_than_equals_path": lambda v, c: isinstance(v, str) and v <= extract_path(input_data, c),
        "string_greater_than_equals": lambda v, c: isinstance(v, str) and v >= c,
        "string_greater_than_equals_path": lambda v, c: isinstance(v, str) and v >= extract_path(input_data, c),
        "string_matches": _string_matches,

        # Numeric comparisons
        "numeric_equals": lambda v, c: isinstance(v, (int, float)) and v == c,
        "numeric_equals_path": lambda v, c: isinstance(v, (int, float)) and v == extract_path(input_data, c),
        "numeric_less_than": lambda v, c: isinstance(v, (int, float)) and v < c,
        "numeric_less_than_path": lambda v, c: isinstance(v, (int, float)) and v < extract_path(input_data, c),
        "numeric_greater_than": lambda v, c: isinstance(v, (int, float)) and v > c,
        "numeric_greater_than_path": lambda v, c: isinstance(v, (int, float)) and v > extract_path(input_data, c),
        "numeric_less_than_equals": lambda v, c: isinstance(v, (int, float)) and v <= c,
        "numeric_less_than_equals_path": lambda v, c: isinstance(v, (int, float)) and v <= extract_path(input_data, c),
        "numeric_greater_than_equals": lambda v, c: isinstance(v, (int, float)) and v >= c,
        "numeric_greater_than_equals_path": lambda v, c: isinstance(v, (int, float)) and v >= extract_path(input_data, c),

        # Boolean comparisons
        "boolean_equals": lambda v, c: isinstance(v, bool) and v == c,
        "boolean_equals_path": lambda v, c: isinstance(v, bool) and v == extract_path(input_data, c),

        # Timestamp comparisons
        "timestamp_equals": lambda v, c: _compare_timestamps(v, c, lambda a, b: a == b),
        "timestamp_equals_path": lambda v, c: _compare_timestamps(v, extract_path(input_data, c), lambda a, b: a == b),
        "timestamp_less_than": lambda v, c: _compare_timestamps(v, c, lambda a, b: a < b),
        "timestamp_less_than_path": lambda v, c: _compare_timestamps(v, extract_path(input_data, c), lambda a, b: a < b),
        "timestamp_greater_than": lambda v, c: _compare_timestamps(v, c, lambda a, b: a > b),
        "timestamp_greater_than_path": lambda v, c: _compare_timestamps(v, extract_path(input_data, c), lambda a, b: a > b),
        "timestamp_less_than_equals": lambda v, c: _compare_timestamps(v, c, lambda a, b: a <= b),
        "timestamp_less_than_equals_path": lambda v, c: _compare_timestamps(v, extract_path(input_data, c), lambda a, b: a <= b),
        "timestamp_greater_than_equals": lambda v, c: _compare_timestamps(v, c, lambda a, b: a >= b),
        "timestamp_greater_than_equals_path": lambda v, c: _compare_timestamps(v, extract_path(input_data, c), lambda a, b: a >= b),

        # Type checks
        "is_null": lambda v, c: (v is None) == c,
        "is_present": lambda v, c: (v is not None) == c,
        "is_numeric": lambda v, c: isinstance(v, (int, float)) == c,
        "is_string": lambda v, c: isinstance(v, str) == c,
        "is_boolean": lambda v, c: isinstance(v, bool) == c,
        "is_timestamp": lambda v, c: _is_timestamp(v) == c,
    }

    for op_name, op_func in comparison_operators.items():
        # Convert from snake_case to the key format in the rule
        rule_key = op_name
        if rule_key in rule:
            try:
                return op_func(value, rule[rule_key])
            except Exception:
                return False

    return False


def _string_matches(value: Any, pattern: str) -> bool:
    """Check if string matches pattern with wildcards.

    Step Functions uses a simple wildcard syntax:
    - * matches any sequence of characters
    - \\* matches literal *
    - \\\\ matches literal \\

    Args:
        value: Value to check
        pattern: Pattern with wildcards

    Returns:
        True if value matches pattern
    """
    if not isinstance(value, str):
        return False

    # Convert Step Functions pattern to regex
    # First, escape special regex chars except *
    regex_pattern = ""
    i = 0
    while i < len(pattern):
        char = pattern[i]
        if char == "\\" and i + 1 < len(pattern):
            next_char = pattern[i + 1]
            if next_char == "*":
                regex_pattern += re.escape("*")
                i += 2
                continue
            elif next_char == "\\":
                regex_pattern += re.escape("\\")
                i += 2
                continue
        if char == "*":
            regex_pattern += ".*"
        else:
            regex_pattern += re.escape(char)
        i += 1

    regex_pattern = f"^{regex_pattern}$"

    try:
        return bool(re.match(regex_pattern, value))
    except re.error:
        return False


def _compare_timestamps(value: Any, comparison: Any, op: callable) -> bool:
    """Compare two timestamp values.

    Args:
        value: First timestamp (from variable)
        comparison: Second timestamp (from rule)
        op: Comparison function

    Returns:
        True if comparison succeeds
    """
    if not isinstance(value, str) or not isinstance(comparison, str):
        return False

    try:
        dt1 = _parse_timestamp(value)
        dt2 = _parse_timestamp(comparison)
        return op(dt1, dt2)
    except ValueError:
        return False


def _parse_timestamp(value: str) -> datetime:
    """Parse ISO 8601 timestamp.

    Args:
        value: Timestamp string

    Returns:
        datetime object
    """
    # Handle Z suffix
    value = value.replace("Z", "+00:00")
    return datetime.fromisoformat(value)


def _is_timestamp(value: Any) -> bool:
    """Check if value is a valid timestamp string.

    Args:
        value: Value to check

    Returns:
        True if valid timestamp
    """
    if not isinstance(value, str):
        return False

    try:
        _parse_timestamp(value)
        return True
    except ValueError:
        return False
