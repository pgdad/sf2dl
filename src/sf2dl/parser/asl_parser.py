"""ASL (Amazon States Language) Parser.

Parses Step Functions JSON definitions into internal representation.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class StateType(str, Enum):
    """Step Functions state types."""

    TASK = "Task"
    PASS = "Pass"
    CHOICE = "Choice"
    WAIT = "Wait"
    SUCCEED = "Succeed"
    FAIL = "Fail"
    PARALLEL = "Parallel"
    MAP = "Map"


@dataclass
class RetryConfig:
    """Retry configuration for a state."""

    error_equals: list[str]
    interval_seconds: int = 1
    max_attempts: int = 3
    backoff_rate: float = 2.0
    max_delay_seconds: int | None = None
    jitter_strategy: str | None = None


@dataclass
class CatchConfig:
    """Catch configuration for error handling."""

    error_equals: list[str]
    next_state: str
    result_path: str | None = None


@dataclass
class ChoiceRule:
    """A single choice rule with comparison and next state."""

    variable: str
    comparison_operator: str
    comparison_value: Any
    next_state: str
    # For nested And/Or/Not rules
    and_rules: list[ChoiceRule] | None = None
    or_rules: list[ChoiceRule] | None = None
    not_rule: ChoiceRule | None = None


@dataclass
class State:
    """Base state representation."""

    name: str
    state_type: StateType
    comment: str | None = None
    input_path: str | None = None
    output_path: str | None = None
    result_path: str | None = None
    parameters: dict[str, Any] | None = None
    result_selector: dict[str, Any] | None = None
    next_state: str | None = None
    end: bool = False

    # Task-specific
    resource: str | None = None
    timeout_seconds: int | None = None
    timeout_seconds_path: str | None = None
    heartbeat_seconds: int | None = None
    heartbeat_seconds_path: str | None = None
    retry: list[RetryConfig] = field(default_factory=list)
    catch: list[CatchConfig] = field(default_factory=list)

    # Pass-specific
    result: Any | None = None

    # Choice-specific
    choices: list[ChoiceRule] = field(default_factory=list)
    default: str | None = None

    # Wait-specific
    seconds: int | None = None
    seconds_path: str | None = None
    timestamp: str | None = None
    timestamp_path: str | None = None

    # Fail-specific
    error: str | None = None
    cause: str | None = None

    # Parallel/Map-specific
    branches: list[StateMachine] = field(default_factory=list)
    items_path: str | None = None
    item_processor: StateMachine | None = None
    max_concurrency: int | None = None
    item_selector: dict[str, Any] | None = None


@dataclass
class StateMachine:
    """Complete state machine representation."""

    start_at: str
    states: dict[str, State]
    comment: str | None = None
    version: str | None = None
    timeout_seconds: int | None = None


def _parse_retry_config(retry_data: dict[str, Any]) -> RetryConfig:
    """Parse retry configuration from ASL."""
    return RetryConfig(
        error_equals=retry_data.get("ErrorEquals", []),
        interval_seconds=retry_data.get("IntervalSeconds", 1),
        max_attempts=retry_data.get("MaxAttempts", 3),
        backoff_rate=retry_data.get("BackoffRate", 2.0),
        max_delay_seconds=retry_data.get("MaxDelaySeconds"),
        jitter_strategy=retry_data.get("JitterStrategy"),
    )


def _parse_catch_config(catch_data: dict[str, Any]) -> CatchConfig:
    """Parse catch configuration from ASL."""
    return CatchConfig(
        error_equals=catch_data.get("ErrorEquals", []),
        next_state=catch_data["Next"],
        result_path=catch_data.get("ResultPath"),
    )


def _parse_choice_rule(rule_data: dict[str, Any]) -> ChoiceRule:
    """Parse a choice rule from ASL."""
    # Handle nested And/Or/Not rules
    if "And" in rule_data:
        return ChoiceRule(
            variable="",
            comparison_operator="And",
            comparison_value=None,
            next_state=rule_data.get("Next", ""),
            and_rules=[_parse_choice_rule(r) for r in rule_data["And"]],
        )
    if "Or" in rule_data:
        return ChoiceRule(
            variable="",
            comparison_operator="Or",
            comparison_value=None,
            next_state=rule_data.get("Next", ""),
            or_rules=[_parse_choice_rule(r) for r in rule_data["Or"]],
        )
    if "Not" in rule_data:
        return ChoiceRule(
            variable="",
            comparison_operator="Not",
            comparison_value=None,
            next_state=rule_data.get("Next", ""),
            not_rule=_parse_choice_rule(rule_data["Not"]),
        )

    # Simple comparison rule
    variable = rule_data.get("Variable", "")
    comparison_operators = [
        "StringEquals",
        "StringEqualsPath",
        "StringLessThan",
        "StringLessThanPath",
        "StringGreaterThan",
        "StringGreaterThanPath",
        "StringLessThanEquals",
        "StringLessThanEqualsPath",
        "StringGreaterThanEquals",
        "StringGreaterThanEqualsPath",
        "StringMatches",
        "NumericEquals",
        "NumericEqualsPath",
        "NumericLessThan",
        "NumericLessThanPath",
        "NumericGreaterThan",
        "NumericGreaterThanPath",
        "NumericLessThanEquals",
        "NumericLessThanEqualsPath",
        "NumericGreaterThanEquals",
        "NumericGreaterThanEqualsPath",
        "BooleanEquals",
        "BooleanEqualsPath",
        "TimestampEquals",
        "TimestampEqualsPath",
        "TimestampLessThan",
        "TimestampLessThanPath",
        "TimestampGreaterThan",
        "TimestampGreaterThanPath",
        "TimestampLessThanEquals",
        "TimestampLessThanEqualsPath",
        "TimestampGreaterThanEquals",
        "TimestampGreaterThanEqualsPath",
        "IsNull",
        "IsPresent",
        "IsNumeric",
        "IsString",
        "IsBoolean",
        "IsTimestamp",
    ]

    for op in comparison_operators:
        if op in rule_data:
            return ChoiceRule(
                variable=variable,
                comparison_operator=op,
                comparison_value=rule_data[op],
                next_state=rule_data.get("Next", ""),
            )

    raise ValueError(f"Unknown choice rule format: {rule_data}")


def _parse_state(name: str, state_data: dict[str, Any]) -> State:
    """Parse a single state from ASL."""
    state_type = StateType(state_data["Type"])

    state = State(
        name=name,
        state_type=state_type,
        comment=state_data.get("Comment"),
        input_path=state_data.get("InputPath"),
        output_path=state_data.get("OutputPath"),
        result_path=state_data.get("ResultPath"),
        parameters=state_data.get("Parameters"),
        result_selector=state_data.get("ResultSelector"),
        next_state=state_data.get("Next"),
        end=state_data.get("End", False),
    )

    # Task-specific fields
    if state_type == StateType.TASK:
        state.resource = state_data.get("Resource")
        state.timeout_seconds = state_data.get("TimeoutSeconds")
        state.timeout_seconds_path = state_data.get("TimeoutSecondsPath")
        state.heartbeat_seconds = state_data.get("HeartbeatSeconds")
        state.heartbeat_seconds_path = state_data.get("HeartbeatSecondsPath")
        state.retry = [_parse_retry_config(r) for r in state_data.get("Retry", [])]
        state.catch = [_parse_catch_config(c) for c in state_data.get("Catch", [])]

    # Pass-specific fields
    elif state_type == StateType.PASS:
        state.result = state_data.get("Result")

    # Choice-specific fields
    elif state_type == StateType.CHOICE:
        state.choices = [_parse_choice_rule(c) for c in state_data.get("Choices", [])]
        state.default = state_data.get("Default")

    # Wait-specific fields
    elif state_type == StateType.WAIT:
        state.seconds = state_data.get("Seconds")
        state.seconds_path = state_data.get("SecondsPath")
        state.timestamp = state_data.get("Timestamp")
        state.timestamp_path = state_data.get("TimestampPath")

    # Fail-specific fields
    elif state_type == StateType.FAIL:
        state.error = state_data.get("Error")
        state.cause = state_data.get("Cause")

    # Parallel-specific fields
    elif state_type == StateType.PARALLEL:
        state.branches = [
            _parse_state_machine(branch) for branch in state_data.get("Branches", [])
        ]
        state.retry = [_parse_retry_config(r) for r in state_data.get("Retry", [])]
        state.catch = [_parse_catch_config(c) for c in state_data.get("Catch", [])]

    # Map-specific fields
    elif state_type == StateType.MAP:
        state.items_path = state_data.get("ItemsPath")
        state.max_concurrency = state_data.get("MaxConcurrency")
        state.item_selector = state_data.get("ItemSelector")
        if "ItemProcessor" in state_data:
            state.item_processor = _parse_state_machine(state_data["ItemProcessor"])
        elif "Iterator" in state_data:
            # Legacy Iterator field
            state.item_processor = _parse_state_machine(state_data["Iterator"])
        state.retry = [_parse_retry_config(r) for r in state_data.get("Retry", [])]
        state.catch = [_parse_catch_config(c) for c in state_data.get("Catch", [])]

    return state


def _parse_state_machine(data: dict[str, Any]) -> StateMachine:
    """Parse a state machine from ASL data."""
    states = {}
    for state_name, state_data in data.get("States", {}).items():
        states[state_name] = _parse_state(state_name, state_data)

    return StateMachine(
        start_at=data["StartAt"],
        states=states,
        comment=data.get("Comment"),
        version=data.get("Version"),
        timeout_seconds=data.get("TimeoutSeconds"),
    )


def parse_asl(source: str | Path | dict[str, Any]) -> StateMachine:
    """Parse ASL from a file path, JSON string, or dictionary.

    Args:
        source: File path, JSON string, or dictionary containing ASL definition

    Returns:
        Parsed StateMachine object

    Raises:
        ValueError: If the ASL is invalid
        FileNotFoundError: If the file doesn't exist
    """
    if isinstance(source, dict):
        data = source
    elif isinstance(source, Path) or (isinstance(source, str) and Path(source).exists()):
        path = Path(source)
        with open(path) as f:
            data = json.load(f)
    else:
        # Assume it's a JSON string
        data = json.loads(source)

    return _parse_state_machine(data)
