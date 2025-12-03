"""ASL Validator.

Validates Step Functions state machine definitions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sf2dl.parser.asl_parser import StateMachine, State

from sf2dl.parser.asl_parser import StateType


@dataclass
class ValidationError:
    """Validation error with location and message."""

    path: str
    message: str
    severity: str = "error"  # "error" or "warning"


@dataclass
class ValidationResult:
    """Result of validation."""

    valid: bool
    errors: list[ValidationError]
    warnings: list[ValidationError]

    def __bool__(self) -> bool:
        return self.valid


def _validate_state_transitions(
    state_machine: StateMachine, errors: list[ValidationError], path: str = ""
) -> None:
    """Validate that all state transitions reference valid states."""
    valid_states = set(state_machine.states.keys())

    # Check StartAt
    if state_machine.start_at not in valid_states:
        errors.append(
            ValidationError(
                path=f"{path}StartAt",
                message=f"StartAt references non-existent state: {state_machine.start_at}",
            )
        )

    for state_name, state in state_machine.states.items():
        state_path = f"{path}States.{state_name}"

        # Check Next
        if state.next_state and state.next_state not in valid_states:
            errors.append(
                ValidationError(
                    path=f"{state_path}.Next",
                    message=f"Next references non-existent state: {state.next_state}",
                )
            )

        # Check Choice rules
        for i, choice in enumerate(state.choices):
            if choice.next_state and choice.next_state not in valid_states:
                errors.append(
                    ValidationError(
                        path=f"{state_path}.Choices[{i}].Next",
                        message=f"Choice references non-existent state: {choice.next_state}",
                    )
                )

        # Check Default
        if state.default and state.default not in valid_states:
            errors.append(
                ValidationError(
                    path=f"{state_path}.Default",
                    message=f"Default references non-existent state: {state.default}",
                )
            )

        # Check Catch
        for i, catch in enumerate(state.catch):
            if catch.next_state not in valid_states:
                errors.append(
                    ValidationError(
                        path=f"{state_path}.Catch[{i}].Next",
                        message=f"Catch references non-existent state: {catch.next_state}",
                    )
                )

        # Recursively validate branches and item processors
        for i, branch in enumerate(state.branches):
            _validate_state_transitions(branch, errors, f"{state_path}.Branches[{i}].")

        if state.item_processor:
            _validate_state_transitions(
                state.item_processor, errors, f"{state_path}.ItemProcessor."
            )


def _validate_terminal_states(
    state_machine: StateMachine, errors: list[ValidationError], path: str = ""
) -> None:
    """Validate that terminal conditions are properly set."""
    for state_name, state in state_machine.states.items():
        state_path = f"{path}States.{state_name}"

        # Check that non-terminal states have Next or are terminal types
        terminal_types = {StateType.SUCCEED, StateType.FAIL, StateType.CHOICE}

        if state.state_type not in terminal_types:
            if not state.end and not state.next_state:
                errors.append(
                    ValidationError(
                        path=state_path,
                        message=f"State must have 'Next' or 'End: true': {state_name}",
                    )
                )

        # Choice states must not have End or Next at state level
        if state.state_type == StateType.CHOICE:
            if state.end or state.next_state:
                errors.append(
                    ValidationError(
                        path=state_path,
                        message="Choice state must not have 'Next' or 'End' at state level",
                    )
                )
            if not state.choices:
                errors.append(
                    ValidationError(
                        path=state_path,
                        message="Choice state must have at least one choice rule",
                    )
                )

        # Recursively validate branches
        for i, branch in enumerate(state.branches):
            _validate_terminal_states(branch, errors, f"{state_path}.Branches[{i}].")

        if state.item_processor:
            _validate_terminal_states(
                state.item_processor, errors, f"{state_path}.ItemProcessor."
            )


def _validate_task_states(
    state_machine: StateMachine, errors: list[ValidationError], path: str = ""
) -> None:
    """Validate Task state configurations."""
    for state_name, state in state_machine.states.items():
        state_path = f"{path}States.{state_name}"

        if state.state_type == StateType.TASK:
            if not state.resource:
                errors.append(
                    ValidationError(
                        path=state_path,
                        message="Task state must have a Resource",
                    )
                )

        # Recursively validate branches
        for i, branch in enumerate(state.branches):
            _validate_task_states(branch, errors, f"{state_path}.Branches[{i}].")

        if state.item_processor:
            _validate_task_states(
                state.item_processor, errors, f"{state_path}.ItemProcessor."
            )


def _validate_wait_states(
    state_machine: StateMachine, errors: list[ValidationError], path: str = ""
) -> None:
    """Validate Wait state configurations."""
    for state_name, state in state_machine.states.items():
        state_path = f"{path}States.{state_name}"

        if state.state_type == StateType.WAIT:
            wait_fields = [
                state.seconds,
                state.seconds_path,
                state.timestamp,
                state.timestamp_path,
            ]
            specified = sum(1 for f in wait_fields if f is not None)
            if specified != 1:
                errors.append(
                    ValidationError(
                        path=state_path,
                        message="Wait state must have exactly one of: Seconds, SecondsPath, Timestamp, TimestampPath",
                    )
                )

        # Recursively validate branches
        for i, branch in enumerate(state.branches):
            _validate_wait_states(branch, errors, f"{state_path}.Branches[{i}].")

        if state.item_processor:
            _validate_wait_states(
                state.item_processor, errors, f"{state_path}.ItemProcessor."
            )


def _check_reachability(
    state_machine: StateMachine, warnings: list[ValidationError], path: str = ""
) -> None:
    """Check for unreachable states (warning only)."""
    reachable: set[str] = {state_machine.start_at}
    to_visit = [state_machine.start_at]

    while to_visit:
        current = to_visit.pop()
        if current not in state_machine.states:
            continue

        state = state_machine.states[current]

        # Add Next state
        if state.next_state and state.next_state not in reachable:
            reachable.add(state.next_state)
            to_visit.append(state.next_state)

        # Add Choice targets
        for choice in state.choices:
            if choice.next_state and choice.next_state not in reachable:
                reachable.add(choice.next_state)
                to_visit.append(choice.next_state)

        # Add Default
        if state.default and state.default not in reachable:
            reachable.add(state.default)
            to_visit.append(state.default)

        # Add Catch targets
        for catch in state.catch:
            if catch.next_state not in reachable:
                reachable.add(catch.next_state)
                to_visit.append(catch.next_state)

    # Check for unreachable states
    unreachable = set(state_machine.states.keys()) - reachable
    for state_name in unreachable:
        warnings.append(
            ValidationError(
                path=f"{path}States.{state_name}",
                message=f"State '{state_name}' is unreachable",
                severity="warning",
            )
        )


def validate_state_machine(state_machine: StateMachine) -> ValidationResult:
    """Validate a state machine.

    Args:
        state_machine: Parsed state machine to validate

    Returns:
        ValidationResult with errors and warnings
    """
    errors: list[ValidationError] = []
    warnings: list[ValidationError] = []

    # Run all validations
    _validate_state_transitions(state_machine, errors)
    _validate_terminal_states(state_machine, errors)
    _validate_task_states(state_machine, errors)
    _validate_wait_states(state_machine, errors)
    _check_reachability(state_machine, warnings)

    return ValidationResult(
        valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
    )
