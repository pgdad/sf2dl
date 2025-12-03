"""Durable Execution SDK - AWS-compatible decorators and context for durable Lambda functions.

This SDK provides decorators and context objects that mimic the AWS Durable Execution SDK,
enabling checkpoint-and-replay execution patterns for long-running workflows.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, TypeVar, Generic

from durable_runtime.state_store import S3StateStore, ExecutionState, ExecutionStatus

logger = logging.getLogger(__name__)

T = TypeVar('T')


@dataclass
class Duration:
    """Duration configuration for waits."""

    _seconds: float

    @classmethod
    def from_seconds(cls, seconds: float) -> Duration:
        """Create duration from seconds."""
        return cls(_seconds=seconds)

    @classmethod
    def from_minutes(cls, minutes: float) -> Duration:
        """Create duration from minutes."""
        return cls(_seconds=minutes * 60)

    @classmethod
    def from_hours(cls, hours: float) -> Duration:
        """Create duration from hours."""
        return cls(_seconds=hours * 3600)

    @property
    def total_seconds(self) -> float:
        return self._seconds


@dataclass
class StepConfig:
    """Configuration for a durable step."""

    name: str | None = None
    max_attempts: int = 3
    backoff_rate: float = 2.0
    interval_seconds: float = 1.0


@dataclass
class StepContext:
    """Context passed to step functions."""

    execution_id: str
    step_name: str
    attempt: int = 1

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger(f"durable.step.{self.step_name}")


@dataclass
class CheckpointEntry:
    """A checkpoint entry in the execution log."""

    step_name: str
    result: Any
    timestamp: str
    step_type: str = "step"  # step, wait, parallel


@dataclass
class DurableContext:
    """Context object for durable execution.

    Provides methods for durable operations like step() and wait()
    that create checkpoints and enable replay.
    """

    execution_id: str
    _state_store: S3StateStore
    _checkpoints: list[CheckpointEntry] = field(default_factory=list)
    _checkpoint_index: int = 0
    _is_replay: bool = False
    _input_data: Any = None
    _lambda_context: Any = None

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger(f"durable.execution.{self.execution_id}")

    def step(self, step_result: Any, name: str | None = None, config: StepConfig | None = None) -> Any:
        """Execute a step with checkpointing.

        If replaying, returns the stored result. Otherwise, executes
        the step and stores the result.

        Args:
            step_result: The result from calling a @durable_step decorated function
            name: Optional step name for the checkpoint
            config: Optional step configuration

        Returns:
            The step result (either from execution or replay)
        """
        step_name = name or f"step_{self._checkpoint_index}"

        # Check if we're replaying and have this checkpoint
        if self._checkpoint_index < len(self._checkpoints):
            checkpoint = self._checkpoints[self._checkpoint_index]
            if checkpoint.step_name == step_name:
                self.logger.info(f"Replaying step '{step_name}' from checkpoint")
                self._checkpoint_index += 1
                return checkpoint.result

        # Execute the step (step_result is already computed by the decorated function)
        self.logger.info(f"Executing step '{step_name}'")

        # Create checkpoint
        checkpoint = CheckpointEntry(
            step_name=step_name,
            result=step_result,
            timestamp=datetime.now(timezone.utc).isoformat(),
            step_type="step",
        )
        self._checkpoints.append(checkpoint)
        self._checkpoint_index += 1

        # Persist checkpoint
        self._save_checkpoints()

        return step_result

    def wait(self, duration: Duration | int | float) -> None:
        """Wait for a duration without consuming compute resources.

        Creates a checkpoint, and if the wait is longer than the Lambda
        timeout threshold, terminates and schedules resumption.

        Args:
            duration: Duration to wait (Duration object or seconds)
        """
        if isinstance(duration, Duration):
            seconds = duration.total_seconds
        else:
            seconds = float(duration)

        step_name = f"wait_{self._checkpoint_index}"

        # Check if we're replaying and have this checkpoint
        if self._checkpoint_index < len(self._checkpoints):
            checkpoint = self._checkpoints[self._checkpoint_index]
            if checkpoint.step_name == step_name and checkpoint.step_type == "wait":
                # Check if wait has completed
                wait_until = datetime.fromisoformat(checkpoint.result["wait_until"])
                now = datetime.now(timezone.utc)

                if now >= wait_until:
                    self.logger.info(f"Wait '{step_name}' completed")
                    self._checkpoint_index += 1
                    return
                else:
                    # Still waiting - need to pause execution
                    remaining = (wait_until - now).total_seconds()
                    self.logger.info(f"Wait '{step_name}' still pending, {remaining:.1f}s remaining")

                    if remaining <= 60:  # Short wait - do synchronously
                        time.sleep(remaining)
                        self._checkpoint_index += 1
                        return
                    else:
                        # Long wait - raise to trigger Lambda exit and reschedule
                        raise DurableWaitPending(
                            execution_id=self.execution_id,
                            wait_until=wait_until,
                            remaining_seconds=remaining,
                        )

        # New wait - create checkpoint
        wait_until = datetime.now(timezone.utc).timestamp() + seconds
        wait_until_dt = datetime.fromtimestamp(wait_until, tz=timezone.utc)

        checkpoint = CheckpointEntry(
            step_name=step_name,
            result={
                "wait_seconds": seconds,
                "wait_until": wait_until_dt.isoformat(),
            },
            timestamp=datetime.now(timezone.utc).isoformat(),
            step_type="wait",
        )
        self._checkpoints.append(checkpoint)
        self._save_checkpoints()

        self.logger.info(f"Created wait checkpoint '{step_name}' for {seconds}s")

        # For short waits, do synchronously
        if seconds <= 60:
            time.sleep(seconds)
            self._checkpoint_index += 1
            return

        # For long waits, raise to trigger Lambda exit and reschedule
        raise DurableWaitPending(
            execution_id=self.execution_id,
            wait_until=wait_until_dt,
            remaining_seconds=seconds,
        )

    def parallel(self, *branches: Callable[[DurableContext], Any]) -> list[Any]:
        """Execute multiple branches in parallel.

        Note: Current implementation executes sequentially for simplicity.

        Args:
            *branches: Functions that take a child context and return a result

        Returns:
            List of results from each branch
        """
        step_name = f"parallel_{self._checkpoint_index}"

        # Check if we're replaying
        if self._checkpoint_index < len(self._checkpoints):
            checkpoint = self._checkpoints[self._checkpoint_index]
            if checkpoint.step_name == step_name and checkpoint.step_type == "parallel":
                self.logger.info(f"Replaying parallel '{step_name}' from checkpoint")
                self._checkpoint_index += 1
                return checkpoint.result

        # Execute branches (sequentially for now)
        results = []
        for i, branch in enumerate(branches):
            # Create child context for branch
            child_context = DurableContext(
                execution_id=f"{self.execution_id}_branch_{i}",
                _state_store=self._state_store,
                _checkpoints=[],
                _checkpoint_index=0,
                _input_data=self._input_data,
            )
            result = branch(child_context)
            results.append(result)

        # Create checkpoint
        checkpoint = CheckpointEntry(
            step_name=step_name,
            result=results,
            timestamp=datetime.now(timezone.utc).isoformat(),
            step_type="parallel",
        )
        self._checkpoints.append(checkpoint)
        self._checkpoint_index += 1
        self._save_checkpoints()

        return results

    def _save_checkpoints(self) -> None:
        """Persist checkpoints to state store."""
        checkpoint_data = [
            {
                "step_name": cp.step_name,
                "result": cp.result,
                "timestamp": cp.timestamp,
                "step_type": cp.step_type,
            }
            for cp in self._checkpoints
        ]

        self._state_store.save_checkpoints(self.execution_id, checkpoint_data)

    def _load_checkpoints(self) -> None:
        """Load checkpoints from state store."""
        checkpoint_data = self._state_store.load_checkpoints(self.execution_id)

        self._checkpoints = [
            CheckpointEntry(
                step_name=cp["step_name"],
                result=cp["result"],
                timestamp=cp["timestamp"],
                step_type=cp.get("step_type", "step"),
            )
            for cp in checkpoint_data
        ]
        self._is_replay = len(self._checkpoints) > 0


class DurableWaitPending(Exception):
    """Raised when a durable wait is pending and execution should pause."""

    def __init__(self, execution_id: str, wait_until: datetime, remaining_seconds: float):
        self.execution_id = execution_id
        self.wait_until = wait_until
        self.remaining_seconds = remaining_seconds
        super().__init__(f"Wait pending until {wait_until.isoformat()}, {remaining_seconds:.1f}s remaining")


class DurableStepResult(Generic[T]):
    """Wrapper for step results that defers execution."""

    def __init__(self, func: Callable[..., T], args: tuple, kwargs: dict):
        self._func = func
        self._args = args
        self._kwargs = kwargs
        self._result: T | None = None
        self._executed = False

    def execute(self, step_context: StepContext) -> T:
        """Execute the step function."""
        if not self._executed:
            # Inject step_context as first argument
            self._result = self._func(step_context, *self._args, **self._kwargs)
            self._executed = True
        return self._result


def durable_step(func: Callable[..., T]) -> Callable[..., T]:
    """Decorator that marks a function as a durable step.

    The decorated function receives a StepContext as its first argument
    and creates checkpoints automatically.

    Example:
        @durable_step
        def process_payment(step_context, order_id):
            step_context.logger.info(f"Processing payment for {order_id}")
            return {"status": "paid"}
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs) -> T:
        # Create a step context
        step_name = func.__name__
        step_context = StepContext(
            execution_id="pending",  # Will be updated by DurableContext
            step_name=step_name,
        )

        # Execute the function with step context
        return func(step_context, *args, **kwargs)

    # Mark as durable step
    wrapper._is_durable_step = True
    wrapper._step_name = func.__name__

    return wrapper


def durable_execution(func: Callable[[dict, DurableContext], T]) -> Callable[[dict, Any], dict]:
    """Decorator that enables durable execution for a Lambda handler.

    Replaces the standard Lambda context with a DurableContext that
    provides durable operations like step() and wait().

    Example:
        @durable_execution
        def handler(event, context: DurableContext):
            result = context.step(validate_order(event['orderId']), name='validate')
            context.wait(Duration.from_seconds(10))
            return {"status": "completed", "result": result}
    """
    @functools.wraps(func)
    def wrapper(event: dict, lambda_context: Any = None) -> dict:
        # Get or create execution ID
        execution_id = event.get("execution_id") or f"exec-{uuid.uuid4().hex[:12]}"
        is_continuation = event.get("action") == "continue"

        # Initialize state store
        bucket_name = os.environ.get("SF2DL_STATE_BUCKET")
        region = os.environ.get("SF2DL_REGION", os.environ.get("AWS_REGION", "us-east-2"))

        if not bucket_name:
            return {
                "error": "SF2DL_STATE_BUCKET environment variable not set",
                "error_type": "ConfigurationError",
            }

        state_store = S3StateStore(bucket_name=bucket_name, region=region)

        # Create durable context
        context = DurableContext(
            execution_id=execution_id,
            _state_store=state_store,
            _input_data=event.get("input", event),
            _lambda_context=lambda_context,
        )

        # Load existing checkpoints if continuing
        if is_continuation:
            context._load_checkpoints()

        try:
            # Save initial state
            if not is_continuation:
                state_store.save_execution_state(
                    execution_id=execution_id,
                    status="RUNNING",
                    input_data=event.get("input", event),
                )

            # Execute the handler
            input_data = event.get("input", event)
            result = func(input_data, context)

            # Save final state
            state_store.save_execution_state(
                execution_id=execution_id,
                status="SUCCEEDED",
                input_data=event.get("input", event),
                output_data=result,
            )

            return {
                "execution_id": execution_id,
                "status": "SUCCEEDED",
                "output": result,
                "error": None,
            }

        except DurableWaitPending as wait:
            # Save waiting state
            state_store.save_execution_state(
                execution_id=execution_id,
                status="WAITING",
                input_data=event.get("input", event),
                wait_until=wait.wait_until.isoformat(),
            )

            return {
                "execution_id": execution_id,
                "status": "WAITING",
                "wait_until": wait.wait_until.isoformat(),
                "remaining_seconds": wait.remaining_seconds,
                "error": None,
            }

        except Exception as e:
            logger.exception(f"Execution {execution_id} failed")

            # Save failed state
            state_store.save_execution_state(
                execution_id=execution_id,
                status="FAILED",
                input_data=event.get("input", event),
                error={"Error": type(e).__name__, "Cause": str(e)},
            )

            return {
                "execution_id": execution_id,
                "status": "FAILED",
                "output": None,
                "error": str(e),
                "error_type": type(e).__name__,
            }

    return wrapper


# Export all public symbols
__all__ = [
    "Duration",
    "StepConfig",
    "StepContext",
    "DurableContext",
    "DurableWaitPending",
    "durable_step",
    "durable_execution",
]
