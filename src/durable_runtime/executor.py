"""Durable Executor - Main execution engine for state machines.

Orchestrates state machine execution with durable state persistence.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import boto3

from durable_runtime.state_store import (
    S3StateStore,
    ExecutionState,
    ExecutionStatus,
    ConcurrentModificationError,
)
from durable_runtime.jsonpath import process_state_input, process_state_output, extract_path
from durable_runtime.intrinsics import evaluate_intrinsic

logger = logging.getLogger(__name__)


@dataclass
class ExecutionContext:
    """Context object available during execution ($$)."""

    execution: dict[str, Any]
    state: dict[str, Any]
    task: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "Execution": self.execution,
            "State": self.state,
            "Task": self.task,
        }


@dataclass
class StateMachineConfig:
    """Configuration for a state machine."""

    start_at: str
    states: dict[str, dict[str, Any]]
    comment: str | None = None
    timeout_seconds: int | None = None


class DurableExecutor:
    """Executes state machines with durable state persistence."""

    def __init__(
        self,
        state_machine: dict[str, Any] | StateMachineConfig,
        state_store: S3StateStore,
        lambda_client: Any | None = None,
    ):
        """Initialize executor.

        Args:
            state_machine: State machine configuration
            state_store: S3StateStore for persistence
            lambda_client: Optional boto3 Lambda client (created if not provided)
        """
        if isinstance(state_machine, dict):
            self.config = StateMachineConfig(
                start_at=state_machine["start_at"],
                states=state_machine["states"],
                comment=state_machine.get("comment"),
                timeout_seconds=state_machine.get("timeout_seconds"),
            )
        else:
            self.config = state_machine

        self.store = state_store
        self._lambda_client = lambda_client

    @property
    def lambda_client(self) -> Any:
        """Get or create Lambda client."""
        if self._lambda_client is None:
            self._lambda_client = boto3.client("lambda", region_name=self.store.region)
        return self._lambda_client

    def execute(self, event: dict[str, Any], context: Any = None) -> dict[str, Any]:
        """Execute the state machine or continue an existing execution.

        Args:
            event: Lambda event with action and data
            context: Lambda context (optional)

        Returns:
            Response with execution status and output
        """
        action = event.get("action", "start")

        if action == "start":
            return self._start_execution(event.get("input", {}), event.get("execution_id"))
        elif action == "continue":
            return self._continue_execution(event["execution_id"])
        elif action == "status":
            return self._get_status(event["execution_id"])
        elif action == "callback":
            return self._handle_callback(event["task_token"], event.get("output"), event.get("error"))
        else:
            return {"error": f"Unknown action: {action}"}

    def _start_execution(
        self, input_data: Any, execution_id: str | None = None
    ) -> dict[str, Any]:
        """Start a new execution.

        Args:
            input_data: Initial input data
            execution_id: Optional execution ID

        Returns:
            Response with execution_id and status
        """
        try:
            state = self.store.create_execution(
                input_data=input_data,
                start_state=self.config.start_at,
                execution_id=execution_id,
            )

            self.store.add_history_event(
                execution_id=state.execution_id,
                state_name=self.config.start_at,
                event_type="EXECUTION_STARTED",
                details={"input": input_data},
            )

            # Run the execution
            return self._run_execution(state, input_data)

        except ValueError as e:
            return {"error": str(e)}

    def _continue_execution(self, execution_id: str) -> dict[str, Any]:
        """Continue an existing execution.

        Args:
            execution_id: Execution to continue

        Returns:
            Response with current status
        """
        state = self.store.get_execution(execution_id)
        if not state:
            return {"error": f"Execution not found: {execution_id}"}

        if state.status not in (ExecutionStatus.RUNNING, ExecutionStatus.WAITING):
            return {
                "execution_id": execution_id,
                "status": state.status.value,
                "output": state.output_data,
            }

        # Get the current input from state data
        current_input = state.state_data.get("current_input", state.input_data)
        return self._run_execution(state, current_input)

    def _run_execution(self, state: ExecutionState, current_input: Any) -> dict[str, Any]:
        """Run execution loop until completion or wait.

        Args:
            state: Current execution state
            current_input: Current input data

        Returns:
            Response with status and output
        """
        max_iterations = 1000  # Safety limit

        for _ in range(max_iterations):
            if state.status not in (ExecutionStatus.RUNNING,):
                break

            state_config = self.config.states.get(state.current_state)
            if not state_config:
                state = self.store.update_execution(
                    state,
                    new_status=ExecutionStatus.FAILED,
                    error={"Error": "States.Runtime", "Cause": f"Unknown state: {state.current_state}"},
                )
                break

            # Create execution context
            exec_context = ExecutionContext(
                execution={
                    "Id": state.execution_id,
                    "StartTime": state.created_at,
                    "Input": state.input_data,
                },
                state={
                    "Name": state.current_state,
                    "EnteredTime": datetime.now(timezone.utc).isoformat(),
                },
            )

            # Record state entered
            self.store.add_history_event(
                execution_id=state.execution_id,
                state_name=state.current_state,
                event_type="STATE_ENTERED",
                details={"input": current_input},
            )

            # Execute the state
            try:
                result = self._execute_state(
                    state_config, current_input, state, exec_context
                )
            except Exception as e:
                logger.exception(f"Error executing state {state.current_state}")

                # Check for Catch
                next_state, error_output = self._handle_error(
                    state_config, str(e), type(e).__name__, current_input
                )

                if next_state:
                    state = self.store.update_execution(
                        state,
                        new_state_name=next_state,
                        state_data={"current_input": error_output},
                    )
                    current_input = error_output
                    continue
                else:
                    state = self.store.update_execution(
                        state,
                        new_status=ExecutionStatus.FAILED,
                        error={"Error": type(e).__name__, "Cause": str(e)},
                    )
                    break

            # Handle result
            if result.get("wait"):
                # State is waiting (async task, Wait state, etc.)
                state = self.store.update_execution(
                    state,
                    new_status=ExecutionStatus.WAITING,
                    state_data={
                        "current_input": current_input,
                        "wait_type": result.get("wait_type"),
                        "wait_data": result.get("wait_data"),
                    },
                )
                return {
                    "execution_id": state.execution_id,
                    "status": "WAITING",
                    "waiting_for": result.get("wait_type"),
                }

            # Record state exited
            self.store.add_history_event(
                execution_id=state.execution_id,
                state_name=state.current_state,
                event_type="STATE_EXITED",
                details={"output": result.get("output")},
            )

            # Check for terminal state
            if result.get("end"):
                state = self.store.update_execution(
                    state,
                    new_status=result.get("status", ExecutionStatus.SUCCEEDED),
                    output_data=result.get("output"),
                )
                break

            # Move to next state
            next_state = result.get("next")
            if not next_state:
                state = self.store.update_execution(
                    state,
                    new_status=ExecutionStatus.FAILED,
                    error={"Error": "States.Runtime", "Cause": "No next state defined"},
                )
                break

            current_input = result.get("output", current_input)
            state = self.store.update_execution(
                state,
                new_state_name=next_state,
                state_data={"current_input": current_input},
            )

        return {
            "execution_id": state.execution_id,
            "status": state.status.value,
            "output": state.output_data,
            "error": state.error,
        }

    def _execute_state(
        self,
        state_config: dict[str, Any],
        input_data: Any,
        exec_state: ExecutionState,
        context: ExecutionContext,
    ) -> dict[str, Any]:
        """Execute a single state.

        Args:
            state_config: State configuration
            input_data: Input to the state
            exec_state: Current execution state
            context: Execution context

        Returns:
            Result with output, next state, and flags
        """
        state_type = state_config.get("type", "").lower()

        # Process input
        effective_input = process_state_input(
            input_data,
            input_path=state_config.get("input_path"),
            parameters=state_config.get("parameters"),
            context=context.to_dict(),
        )

        # Dispatch to state handler
        handlers = {
            "task": self._execute_task,
            "pass": self._execute_pass,
            "choice": self._execute_choice,
            "wait": self._execute_wait,
            "succeed": self._execute_succeed,
            "fail": self._execute_fail,
            "parallel": self._execute_parallel,
            "map": self._execute_map,
        }

        handler = handlers.get(state_type)
        if not handler:
            raise ValueError(f"Unknown state type: {state_type}")

        result = handler(state_config, effective_input, exec_state, context)

        # Process output if not a special result (wait, choice, etc.)
        if not result.get("skip_output_processing") and "output" in result:
            result["output"] = process_state_output(
                input_data,
                result["output"],
                result_selector=state_config.get("result_selector"),
                result_path=state_config.get("result_path"),
                output_path=state_config.get("output_path"),
                context=context.to_dict(),
            )

        return result

    def _execute_task(
        self,
        config: dict[str, Any],
        input_data: Any,
        exec_state: ExecutionState,
        context: ExecutionContext,
    ) -> dict[str, Any]:
        """Execute Task state."""
        resource = config.get("resource", "")

        # Lambda invocation
        if resource.startswith("arn:aws:lambda:"):
            response = self.lambda_client.invoke(
                FunctionName=resource,
                InvocationType="RequestResponse",
                Payload=json.dumps(input_data),
            )

            if response.get("FunctionError"):
                error_payload = json.loads(response["Payload"].read())
                raise RuntimeError(error_payload.get("errorMessage", "Lambda execution failed"))

            result = json.loads(response["Payload"].read())

            return {
                "output": result,
                "next": config.get("next"),
                "end": config.get("end", False),
            }

        # AWS SDK integration
        elif "aws-sdk:" in resource:
            return self._execute_sdk_task(resource, input_data, config)

        # Callback pattern (for activities)
        elif ".waitForTaskToken" in resource or config.get("wait_for_task_token"):
            task_token = str(uuid.uuid4())

            # Store callback token
            self.store.store_callback_token(
                task_token=task_token,
                execution_id=exec_state.execution_id,
                state_name=exec_state.current_state,
            )

            # Add token to input for the task
            task_input = {**input_data, "TaskToken": task_token}

            # Invoke the task asynchronously
            if resource.startswith("arn:aws:lambda:"):
                self.lambda_client.invoke(
                    FunctionName=resource.replace(".waitForTaskToken", ""),
                    InvocationType="Event",
                    Payload=json.dumps(task_input),
                )

            return {
                "wait": True,
                "wait_type": "task_token",
                "wait_data": {"task_token": task_token},
            }

        else:
            raise ValueError(f"Unsupported resource type: {resource}")

    def _execute_sdk_task(
        self, resource: str, input_data: dict[str, Any], config: dict[str, Any]
    ) -> dict[str, Any]:
        """Execute AWS SDK integration task."""
        # Parse resource: arn:aws:states:::aws-sdk:service:action
        parts = resource.split(":")
        service = parts[-2].lower()
        action = parts[-1]

        # Create boto3 client
        client = boto3.client(service, region_name=self.store.region)

        # Convert action to method name (e.g., PutObject -> put_object)
        method_name = "".join(
            ["_" + c.lower() if c.isupper() else c for c in action]
        ).lstrip("_")

        method = getattr(client, method_name)
        result = method(**input_data)

        # Remove response metadata
        result.pop("ResponseMetadata", None)

        return {
            "output": result,
            "next": config.get("next"),
            "end": config.get("end", False),
        }

    def _execute_pass(
        self,
        config: dict[str, Any],
        input_data: Any,
        exec_state: ExecutionState,
        context: ExecutionContext,
    ) -> dict[str, Any]:
        """Execute Pass state."""
        result = config.get("result", input_data)

        return {
            "output": result,
            "next": config.get("next"),
            "end": config.get("end", False),
        }

    def _execute_choice(
        self,
        config: dict[str, Any],
        input_data: Any,
        exec_state: ExecutionState,
        context: ExecutionContext,
    ) -> dict[str, Any]:
        """Execute Choice state."""
        from durable_runtime.states.choice import evaluate_choice_rules

        next_state = evaluate_choice_rules(
            config.get("choices", []),
            config.get("default"),
            input_data,
        )

        if not next_state:
            raise ValueError("No matching choice rule and no default")

        return {
            "output": input_data,
            "next": next_state,
            "skip_output_processing": True,
        }

    def _execute_wait(
        self,
        config: dict[str, Any],
        input_data: Any,
        exec_state: ExecutionState,
        context: ExecutionContext,
    ) -> dict[str, Any]:
        """Execute Wait state."""
        # For simplicity, we'll use a synchronous wait for short durations
        # and a callback pattern for longer waits

        seconds = config.get("seconds")
        if config.get("seconds_path"):
            seconds = extract_path(input_data, config["seconds_path"])

        timestamp = config.get("timestamp")
        if config.get("timestamp_path"):
            timestamp = extract_path(input_data, config["timestamp_path"])

        if seconds is not None:
            if seconds <= 60:  # Short wait - do synchronously
                time.sleep(seconds)
                return {
                    "output": input_data,
                    "next": config.get("next"),
                    "end": config.get("end", False),
                }
            else:
                # Long wait - use callback pattern
                # In production, this would schedule an EventBridge event
                return {
                    "wait": True,
                    "wait_type": "timer",
                    "wait_data": {"seconds": seconds},
                }

        if timestamp is not None:
            target_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            now = datetime.now(timezone.utc)
            wait_seconds = (target_time - now).total_seconds()

            if wait_seconds <= 0:
                return {
                    "output": input_data,
                    "next": config.get("next"),
                    "end": config.get("end", False),
                }
            elif wait_seconds <= 60:
                time.sleep(wait_seconds)
                return {
                    "output": input_data,
                    "next": config.get("next"),
                    "end": config.get("end", False),
                }
            else:
                return {
                    "wait": True,
                    "wait_type": "timer",
                    "wait_data": {"timestamp": timestamp},
                }

        raise ValueError("Wait state must specify Seconds, SecondsPath, Timestamp, or TimestampPath")

    def _execute_succeed(
        self,
        config: dict[str, Any],
        input_data: Any,
        exec_state: ExecutionState,
        context: ExecutionContext,
    ) -> dict[str, Any]:
        """Execute Succeed state."""
        return {
            "output": input_data,
            "end": True,
            "status": ExecutionStatus.SUCCEEDED,
        }

    def _execute_fail(
        self,
        config: dict[str, Any],
        input_data: Any,
        exec_state: ExecutionState,
        context: ExecutionContext,
    ) -> dict[str, Any]:
        """Execute Fail state."""
        error = config.get("error", "States.Fail")
        cause = config.get("cause", "Execution failed")

        raise FailStateError(error, cause)

    def _execute_parallel(
        self,
        config: dict[str, Any],
        input_data: Any,
        exec_state: ExecutionState,
        context: ExecutionContext,
    ) -> dict[str, Any]:
        """Execute Parallel state (sequential for simplicity)."""
        results = []

        for branch in config.get("branches", []):
            # Create sub-executor for branch
            branch_executor = DurableExecutor(
                state_machine={
                    "start_at": branch["start_at"],
                    "states": branch["states"],
                },
                state_store=self.store,
                lambda_client=self._lambda_client,
            )

            # Execute branch
            branch_result = branch_executor._start_execution(input_data)

            if branch_result.get("status") == "FAILED":
                raise RuntimeError(f"Parallel branch failed: {branch_result.get('error')}")

            results.append(branch_result.get("output"))

        return {
            "output": results,
            "next": config.get("next"),
            "end": config.get("end", False),
        }

    def _execute_map(
        self,
        config: dict[str, Any],
        input_data: Any,
        exec_state: ExecutionState,
        context: ExecutionContext,
    ) -> dict[str, Any]:
        """Execute Map state."""
        # Get items to iterate
        items_path = config.get("items_path", "$")
        items = extract_path(input_data, items_path)

        if not isinstance(items, list):
            raise ValueError(f"Map items must be an array, got {type(items)}")

        iterator = config.get("item_processor") or config.get("iterator")
        if not iterator:
            raise ValueError("Map state must have ItemProcessor or Iterator")

        results = []
        max_concurrency = config.get("max_concurrency", 0)  # 0 = unlimited

        for index, item in enumerate(items):
            # Build item input
            if config.get("item_selector"):
                from durable_runtime.jsonpath import apply_parameters

                item_context = {
                    **context.to_dict(),
                    "Map": {"Item": {"Index": index, "Value": item}},
                }
                item_input = apply_parameters(
                    config["item_selector"], input_data, item_context
                )
            else:
                item_input = item

            # Execute iterator
            iter_executor = DurableExecutor(
                state_machine={
                    "start_at": iterator["start_at"],
                    "states": iterator["states"],
                },
                state_store=self.store,
                lambda_client=self._lambda_client,
            )

            iter_result = iter_executor._start_execution(item_input)

            if iter_result.get("status") == "FAILED":
                raise RuntimeError(f"Map iteration {index} failed: {iter_result.get('error')}")

            results.append(iter_result.get("output"))

        return {
            "output": results,
            "next": config.get("next"),
            "end": config.get("end", False),
        }

    def _handle_error(
        self,
        state_config: dict[str, Any],
        error_message: str,
        error_type: str,
        input_data: Any,
    ) -> tuple[str | None, Any]:
        """Handle error with Retry and Catch.

        Returns:
            Tuple of (next_state, output) or (None, None) if unhandled
        """
        # Check Catch blocks
        for catch in state_config.get("catch", []):
            error_equals = catch.get("error_equals", [])

            if "States.ALL" in error_equals or error_type in error_equals:
                next_state = catch.get("next")
                result_path = catch.get("result_path")

                error_output = {"Error": error_type, "Cause": error_message}

                if result_path:
                    from durable_runtime.jsonpath import set_path

                    output = set_path(input_data, result_path, error_output)
                else:
                    output = error_output

                return next_state, output

        return None, None

    def _get_status(self, execution_id: str) -> dict[str, Any]:
        """Get execution status."""
        state = self.store.get_execution(execution_id)
        if not state:
            return {"error": f"Execution not found: {execution_id}"}

        return {
            "execution_id": execution_id,
            "status": state.status.value,
            "current_state": state.current_state,
            "output": state.output_data,
            "error": state.error,
            "created_at": state.created_at,
            "updated_at": state.updated_at,
        }

    def _handle_callback(
        self, task_token: str, output: Any = None, error: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Handle task callback.

        Args:
            task_token: Task token from callback
            output: Task output (if successful)
            error: Error info (if failed)

        Returns:
            Response with execution status
        """
        token_data = self.store.get_callback_token(task_token)
        if not token_data:
            return {"error": f"Unknown task token: {task_token}"}

        execution_id = token_data["execution_id"]
        state = self.store.get_execution(execution_id)

        if not state:
            return {"error": f"Execution not found: {execution_id}"}

        # Clean up token
        self.store.delete_callback_token(task_token)

        if error:
            # Handle as error
            state_config = self.config.states.get(state.current_state, {})
            next_state, error_output = self._handle_error(
                state_config,
                error.get("Cause", "Task failed"),
                error.get("Error", "TaskFailed"),
                state.state_data.get("current_input"),
            )

            if next_state:
                state = self.store.update_execution(
                    state,
                    new_status=ExecutionStatus.RUNNING,
                    new_state_name=next_state,
                    state_data={"current_input": error_output},
                )
                return self._continue_execution(execution_id)
            else:
                state = self.store.update_execution(
                    state,
                    new_status=ExecutionStatus.FAILED,
                    error=error,
                )
                return {
                    "execution_id": execution_id,
                    "status": "FAILED",
                    "error": error,
                }

        # Success - continue execution
        state_config = self.config.states.get(state.current_state, {})

        # Process output
        current_input = state.state_data.get("current_input", state.input_data)
        processed_output = process_state_output(
            current_input,
            output,
            result_selector=state_config.get("result_selector"),
            result_path=state_config.get("result_path"),
            output_path=state_config.get("output_path"),
        )

        # Move to next state
        next_state = state_config.get("next")
        if state_config.get("end"):
            state = self.store.update_execution(
                state,
                new_status=ExecutionStatus.SUCCEEDED,
                output_data=processed_output,
            )
            return {
                "execution_id": execution_id,
                "status": "SUCCEEDED",
                "output": processed_output,
            }

        state = self.store.update_execution(
            state,
            new_status=ExecutionStatus.RUNNING,
            new_state_name=next_state,
            state_data={"current_input": processed_output},
        )

        return self._continue_execution(execution_id)


class FailStateError(Exception):
    """Raised when a Fail state is executed."""

    def __init__(self, error: str, cause: str):
        self.error = error
        self.cause = cause
        super().__init__(f"{error}: {cause}")
