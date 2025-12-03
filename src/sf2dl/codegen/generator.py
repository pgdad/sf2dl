"""Code Generator for SF2DL.

Generates Python Lambda handler code from parsed ASL definitions.
"""

from __future__ import annotations

import json
import re
import os
from pathlib import Path
from typing import Any

from jinja2 import Environment, PackageLoader, select_autoescape

from sf2dl.parser.asl_parser import StateMachine, State, StateType


def _python_value_filter(value: Any) -> str:
    """Jinja2 filter to convert value to Python literal."""
    if value is None:
        return "None"
    elif isinstance(value, bool):
        return "True" if value else "False"
    elif isinstance(value, str):
        return repr(value)
    elif isinstance(value, (int, float)):
        return repr(value)
    elif isinstance(value, dict):
        items = [f"{repr(k)}: {_python_value_filter(v)}" for k, v in value.items()]
        return "{" + ", ".join(items) + "}"
    elif isinstance(value, list):
        items = [_python_value_filter(v) for v in value]
        return "[" + ", ".join(items) + "]"
    else:
        return repr(value)


class CodeGenerator:
    """Generates Python code from state machine definitions."""

    def __init__(self, use_sdk_style: bool = True):
        """Initialize the code generator with Jinja2 templates.

        Args:
            use_sdk_style: If True, generate SDK-style handler with decorators.
                          If False, generate legacy executor-based handler.
        """
        self.use_sdk_style = use_sdk_style
        self.env = Environment(
            loader=PackageLoader("sf2dl.codegen", "templates"),
            autoescape=select_autoescape(),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        # Add custom filter for Python values
        self.env.filters['python_value'] = _python_value_filter
        # Add repr as a global function
        self.env.globals['repr'] = repr

    def generate(self, state_machine: StateMachine, output_dir: Path) -> None:
        """Generate Lambda handler code for a state machine.

        Args:
            state_machine: Parsed state machine
            output_dir: Directory to write generated code
        """
        output_dir.mkdir(parents=True, exist_ok=True)

        if self.use_sdk_style:
            self._generate_sdk_style(state_machine, output_dir)
        else:
            self._generate_legacy_style(state_machine, output_dir)

        # Write config.json for reference
        config = self._generate_config(state_machine)
        (output_dir / "state_machine_config.json").write_text(
            json.dumps(config, indent=2)
        )

        # Write requirements.txt
        requirements = self._generate_requirements()
        (output_dir / "requirements.txt").write_text(requirements)

    def _generate_sdk_style(self, state_machine: StateMachine, output_dir: Path) -> None:
        """Generate SDK-style handler with decorators.

        Args:
            state_machine: Parsed state machine
            output_dir: Directory to write generated code
        """
        # Prepare template data
        steps = []
        choices = []
        all_states = []

        for name, state in state_machine.states.items():
            function_name = self._to_function_name(name)
            state_info = {
                "name": name,
                "function_name": function_name,
                "type": state.state_type.value.lower(),
                "comment": state.comment,
                "next": state.next_state,
                "end": state.end,
            }

            # Add type-specific fields
            if state.state_type == StateType.PASS:
                state_info["parameters"] = state.parameters
                state_info["result"] = state.result
                steps.append(state_info)

            elif state.state_type == StateType.TASK:
                state_info["resource"] = state.resource
                steps.append(state_info)

            elif state.state_type == StateType.CHOICE:
                choice_rules = []
                for rule in state.choices:
                    if rule.variable and rule.comparison_operator:
                        choice_rules.append({
                            "variable": rule.variable,
                            "operator": rule.comparison_operator,
                            "value": rule.comparison_value,
                            "next": rule.next_state,
                        })
                choices.append({
                    "name": name,
                    "function_name": function_name,
                    "rules": choice_rules,
                    "default": state.default,
                })

            elif state.state_type == StateType.WAIT:
                state_info["seconds"] = state.seconds
                state_info["seconds_path"] = state.seconds_path
                state_info["timestamp"] = state.timestamp
                state_info["timestamp_path"] = state.timestamp_path

            elif state.state_type == StateType.SUCCEED:
                steps.append(state_info)

            elif state.state_type == StateType.FAIL:
                state_info["error"] = state.error
                state_info["cause"] = state.cause

            all_states.append(state_info)

        # Render template
        handler_template = self.env.get_template("handler_sdk.py.j2")
        handler_code = handler_template.render(
            comment=state_machine.comment,
            start_at=state_machine.start_at,
            steps=steps,
            choices=choices,
            all_states=all_states,
        )
        (output_dir / "handler.py").write_text(handler_code)

    def _generate_legacy_style(self, state_machine: StateMachine, output_dir: Path) -> None:
        """Generate legacy executor-based handler.

        Args:
            state_machine: Parsed state machine
            output_dir: Directory to write generated code
        """
        config = self._generate_config(state_machine)

        handler_template = self.env.get_template("handler.py.j2")
        handler_code = handler_template.render(
            state_machine_config=self._dict_to_python_literal(config, indent=4),
        )
        (output_dir / "handler.py").write_text(handler_code)

    def _to_function_name(self, state_name: str) -> str:
        """Convert state name to valid Python function name.

        Args:
            state_name: State name (e.g., "ValidateOrder", "Check-Amount")

        Returns:
            Valid Python function name (e.g., "validate_order", "check_amount")
        """
        # Replace non-alphanumeric with underscore
        name = re.sub(r'[^a-zA-Z0-9]', '_', state_name)
        # Convert CamelCase to snake_case
        name = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', name)
        name = re.sub('([a-z0-9])([A-Z])', r'\1_\2', name)
        # Lowercase and clean up multiple underscores
        name = re.sub('_+', '_', name.lower()).strip('_')
        # Ensure doesn't start with number
        if name and name[0].isdigit():
            name = 'state_' + name
        return name or 'unnamed_state'

    def _generate_config(self, state_machine: StateMachine) -> dict[str, Any]:
        """Generate state machine configuration dictionary.

        Args:
            state_machine: Parsed state machine

        Returns:
            Configuration dictionary
        """
        return {
            "start_at": state_machine.start_at,
            "comment": state_machine.comment,
            "timeout_seconds": state_machine.timeout_seconds,
            "states": {
                name: self._convert_state(state)
                for name, state in state_machine.states.items()
            },
        }

    def _convert_state(self, state: State) -> dict[str, Any]:
        """Convert a State to configuration dictionary.

        Args:
            state: Parsed state

        Returns:
            State configuration dictionary
        """
        config: dict[str, Any] = {
            "type": state.state_type.value.lower(),
        }

        # Common fields
        if state.comment:
            config["comment"] = state.comment
        if state.input_path:
            config["input_path"] = state.input_path
        if state.output_path:
            config["output_path"] = state.output_path
        if state.result_path is not None:
            config["result_path"] = state.result_path
        if state.parameters:
            config["parameters"] = state.parameters
        if state.result_selector:
            config["result_selector"] = state.result_selector
        if state.next_state:
            config["next"] = state.next_state
        if state.end:
            config["end"] = True

        # Type-specific fields
        if state.state_type == StateType.TASK:
            config["resource"] = state.resource
            if state.timeout_seconds:
                config["timeout_seconds"] = state.timeout_seconds
            if state.timeout_seconds_path:
                config["timeout_seconds_path"] = state.timeout_seconds_path
            if state.heartbeat_seconds:
                config["heartbeat_seconds"] = state.heartbeat_seconds
            if state.heartbeat_seconds_path:
                config["heartbeat_seconds_path"] = state.heartbeat_seconds_path
            if state.retry:
                config["retry"] = [
                    {
                        "error_equals": r.error_equals,
                        "interval_seconds": r.interval_seconds,
                        "max_attempts": r.max_attempts,
                        "backoff_rate": r.backoff_rate,
                        **({"max_delay_seconds": r.max_delay_seconds} if r.max_delay_seconds else {}),
                        **({"jitter_strategy": r.jitter_strategy} if r.jitter_strategy else {}),
                    }
                    for r in state.retry
                ]
            if state.catch:
                config["catch"] = [
                    {
                        "error_equals": c.error_equals,
                        "next": c.next_state,
                        **({"result_path": c.result_path} if c.result_path else {}),
                    }
                    for c in state.catch
                ]

        elif state.state_type == StateType.PASS:
            if state.result is not None:
                config["result"] = state.result

        elif state.state_type == StateType.CHOICE:
            config["choices"] = [
                self._convert_choice_rule(c) for c in state.choices
            ]
            if state.default:
                config["default"] = state.default

        elif state.state_type == StateType.WAIT:
            if state.seconds is not None:
                config["seconds"] = state.seconds
            if state.seconds_path:
                config["seconds_path"] = state.seconds_path
            if state.timestamp:
                config["timestamp"] = state.timestamp
            if state.timestamp_path:
                config["timestamp_path"] = state.timestamp_path

        elif state.state_type == StateType.FAIL:
            if state.error:
                config["error"] = state.error
            if state.cause:
                config["cause"] = state.cause

        elif state.state_type == StateType.PARALLEL:
            config["branches"] = [
                self._generate_config(branch) for branch in state.branches
            ]
            if state.retry:
                config["retry"] = [
                    {
                        "error_equals": r.error_equals,
                        "interval_seconds": r.interval_seconds,
                        "max_attempts": r.max_attempts,
                        "backoff_rate": r.backoff_rate,
                    }
                    for r in state.retry
                ]
            if state.catch:
                config["catch"] = [
                    {
                        "error_equals": c.error_equals,
                        "next": c.next_state,
                        **({"result_path": c.result_path} if c.result_path else {}),
                    }
                    for c in state.catch
                ]

        elif state.state_type == StateType.MAP:
            if state.items_path:
                config["items_path"] = state.items_path
            if state.item_processor:
                config["item_processor"] = self._generate_config(state.item_processor)
            if state.max_concurrency is not None:
                config["max_concurrency"] = state.max_concurrency
            if state.item_selector:
                config["item_selector"] = state.item_selector
            if state.retry:
                config["retry"] = [
                    {
                        "error_equals": r.error_equals,
                        "interval_seconds": r.interval_seconds,
                        "max_attempts": r.max_attempts,
                        "backoff_rate": r.backoff_rate,
                    }
                    for r in state.retry
                ]
            if state.catch:
                config["catch"] = [
                    {
                        "error_equals": c.error_equals,
                        "next": c.next_state,
                        **({"result_path": c.result_path} if c.result_path else {}),
                    }
                    for c in state.catch
                ]

        return config

    def _convert_choice_rule(self, rule: Any) -> dict[str, Any]:
        """Convert a choice rule to configuration dictionary."""
        from sf2dl.parser.asl_parser import ChoiceRule

        if not isinstance(rule, ChoiceRule):
            return {}

        config: dict[str, Any] = {}

        if rule.and_rules:
            config["and"] = [self._convert_choice_rule(r) for r in rule.and_rules]
        elif rule.or_rules:
            config["or"] = [self._convert_choice_rule(r) for r in rule.or_rules]
        elif rule.not_rule:
            config["not"] = self._convert_choice_rule(rule.not_rule)
        else:
            config["variable"] = rule.variable
            # Convert comparison operator to snake_case for internal use
            op_name = self._camel_to_snake(rule.comparison_operator)
            config[op_name] = rule.comparison_value

        if rule.next_state:
            config["next"] = rule.next_state

        return config

    def _camel_to_snake(self, name: str) -> str:
        """Convert CamelCase to snake_case."""
        import re

        s1 = re.sub("(.)([A-Z][a-z]+)", r"\1_\2", name)
        return re.sub("([a-z0-9])([A-Z])", r"\1_\2", s1).lower()

    def _dict_to_python_literal(self, obj: Any, indent: int = 4, level: int = 0) -> str:
        """Convert a dict to Python literal string with proper indentation.

        Args:
            obj: Object to convert
            indent: Number of spaces per indentation level
            level: Current indentation level

        Returns:
            Python literal string representation
        """
        prefix = " " * (indent * level)
        inner_prefix = " " * (indent * (level + 1))

        if obj is None:
            return "None"
        elif isinstance(obj, bool):
            return "True" if obj else "False"
        elif isinstance(obj, str):
            return repr(obj)
        elif isinstance(obj, (int, float)):
            return repr(obj)
        elif isinstance(obj, list):
            if not obj:
                return "[]"
            items = [
                f"{inner_prefix}{self._dict_to_python_literal(item, indent, level + 1)}"
                for item in obj
            ]
            return "[\n" + ",\n".join(items) + f"\n{prefix}]"
        elif isinstance(obj, dict):
            if not obj:
                return "{}"
            items = [
                f'{inner_prefix}{repr(k)}: {self._dict_to_python_literal(v, indent, level + 1)}'
                for k, v in obj.items()
            ]
            return "{\n" + ",\n".join(items) + f"\n{prefix}}}"
        else:
            return repr(obj)

    def _generate_requirements(self) -> str:
        """Generate requirements.txt content."""
        return """# SF2DL Durable Lambda Dependencies
boto3>=1.34.0
jsonpath-ng>=1.6.0
"""
