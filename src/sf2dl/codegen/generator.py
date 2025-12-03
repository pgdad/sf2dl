"""Code Generator for SF2DL.

Generates Python Lambda handler code from parsed ASL definitions.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from jinja2 import Environment, PackageLoader, select_autoescape

from sf2dl.parser.asl_parser import StateMachine, State, StateType


class CodeGenerator:
    """Generates Python code from state machine definitions."""

    def __init__(self):
        """Initialize the code generator with Jinja2 templates."""
        self.env = Environment(
            loader=PackageLoader("sf2dl.codegen", "templates"),
            autoescape=select_autoescape(),
            trim_blocks=True,
            lstrip_blocks=True,
        )

    def generate(self, state_machine: StateMachine, output_dir: Path) -> None:
        """Generate Lambda handler code for a state machine.

        Args:
            state_machine: Parsed state machine
            output_dir: Directory to write generated code
        """
        output_dir.mkdir(parents=True, exist_ok=True)

        # Generate state machine config
        config = self._generate_config(state_machine)

        # Write handler.py
        handler_template = self.env.get_template("handler.py.j2")
        handler_code = handler_template.render(
            state_machine_config=self._dict_to_python_literal(config, indent=4),
        )
        (output_dir / "handler.py").write_text(handler_code)

        # Write config.json for reference
        (output_dir / "state_machine_config.json").write_text(
            json.dumps(config, indent=2)
        )

        # Write requirements.txt
        requirements = self._generate_requirements()
        (output_dir / "requirements.txt").write_text(requirements)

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
