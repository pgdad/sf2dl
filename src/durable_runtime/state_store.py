"""S3-based state store for durable execution state.

Provides persistent storage for workflow execution state using S3
with optimistic locking via ETags for concurrency control.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)


class ExecutionStatus(str, Enum):
    """Execution status values."""

    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    WAITING = "WAITING"
    TIMED_OUT = "TIMED_OUT"
    ABORTED = "ABORTED"


@dataclass
class ExecutionState:
    """Current state of a workflow execution."""

    execution_id: str
    current_state: str
    status: ExecutionStatus
    input_data: Any
    output_data: Any | None = None
    state_data: dict[str, Any] = field(default_factory=dict)
    error: dict[str, Any] | None = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    etag: str | None = None  # For optimistic locking

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        data = asdict(self)
        data["status"] = self.status.value
        # Don't include etag in stored data
        del data["etag"]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any], etag: str | None = None) -> ExecutionState:
        """Create from dictionary."""
        data = data.copy()
        data["status"] = ExecutionStatus(data["status"])
        data["etag"] = etag
        return cls(**data)


@dataclass
class HistoryEvent:
    """A single history event for an execution."""

    timestamp: str
    state_name: str
    event_type: str  # STATE_ENTERED, STATE_EXITED, TASK_STARTED, TASK_SUCCEEDED, etc.
    details: dict[str, Any] = field(default_factory=dict)


class S3StateStore:
    """S3-based state store with optimistic locking."""

    def __init__(
        self,
        bucket_name: str | None = None,
        region: str | None = None,
        prefix: str = "executions",
    ):
        """Initialize S3 state store.

        Args:
            bucket_name: S3 bucket name. Defaults to SF2DL_STATE_BUCKET env var.
            region: AWS region. Defaults to SF2DL_REGION or AWS_REGION env var.
            prefix: S3 key prefix for execution data.
        """
        self.bucket_name = bucket_name or os.environ.get("SF2DL_STATE_BUCKET")
        if not self.bucket_name:
            raise ValueError(
                "S3 bucket name must be provided or set via SF2DL_STATE_BUCKET env var"
            )

        self.region = region or os.environ.get("SF2DL_REGION") or os.environ.get("AWS_REGION", "us-east-2")
        self.prefix = prefix

        self._s3_client = boto3.client("s3", region_name=self.region)

    def _state_key(self, execution_id: str) -> str:
        """Get S3 key for execution state."""
        return f"{self.prefix}/{execution_id}/state.json"

    def _history_key(self, execution_id: str, timestamp: str, state_name: str) -> str:
        """Get S3 key for history event."""
        safe_state = state_name.replace("/", "_")
        return f"{self.prefix}/{execution_id}/history/{timestamp}-{safe_state}.json"

    def _callback_key(self, task_token: str) -> str:
        """Get S3 key for callback token."""
        return f"callbacks/{task_token}.json"

    def create_execution(
        self,
        input_data: Any,
        start_state: str,
        execution_id: str | None = None,
    ) -> ExecutionState:
        """Create a new execution.

        Args:
            input_data: Initial input data for the execution
            start_state: Name of the starting state
            execution_id: Optional execution ID (generated if not provided)

        Returns:
            Created ExecutionState
        """
        if execution_id is None:
            execution_id = f"exec-{uuid.uuid4().hex[:12]}"

        state = ExecutionState(
            execution_id=execution_id,
            current_state=start_state,
            status=ExecutionStatus.RUNNING,
            input_data=input_data,
        )

        # Store initial state
        key = self._state_key(execution_id)
        body = json.dumps(state.to_dict(), default=str)

        try:
            response = self._s3_client.put_object(
                Bucket=self.bucket_name,
                Key=key,
                Body=body,
                ContentType="application/json",
                # Only create if doesn't exist
                IfNoneMatch="*",
            )
            state.etag = response.get("ETag", "").strip('"')
        except ClientError as e:
            if e.response["Error"]["Code"] == "PreconditionFailed":
                raise ValueError(f"Execution {execution_id} already exists") from e
            raise

        logger.info(f"Created execution {execution_id}")
        return state

    def get_execution(self, execution_id: str) -> ExecutionState | None:
        """Get execution state.

        Args:
            execution_id: Execution ID to retrieve

        Returns:
            ExecutionState or None if not found
        """
        key = self._state_key(execution_id)

        try:
            response = self._s3_client.get_object(
                Bucket=self.bucket_name,
                Key=key,
            )
            data = json.loads(response["Body"].read().decode("utf-8"))
            etag = response.get("ETag", "").strip('"')
            return ExecutionState.from_dict(data, etag=etag)
        except ClientError as e:
            if e.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise

    def update_execution(
        self,
        state: ExecutionState,
        new_state_name: str | None = None,
        new_status: ExecutionStatus | None = None,
        output_data: Any = None,
        state_data: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
    ) -> ExecutionState:
        """Update execution state with optimistic locking.

        Args:
            state: Current state (must have etag for locking)
            new_state_name: Optional new current state name
            new_status: Optional new status
            output_data: Optional output data
            state_data: Optional state-specific data to merge
            error: Optional error information

        Returns:
            Updated ExecutionState

        Raises:
            ConcurrentModificationError: If state was modified by another process
        """
        if state.etag is None:
            raise ValueError("Cannot update state without etag (use get_execution first)")

        # Create updated state
        updated = ExecutionState(
            execution_id=state.execution_id,
            current_state=new_state_name or state.current_state,
            status=new_status or state.status,
            input_data=state.input_data,
            output_data=output_data if output_data is not None else state.output_data,
            state_data={**state.state_data, **(state_data or {})},
            error=error if error is not None else state.error,
            created_at=state.created_at,
            updated_at=datetime.now(timezone.utc).isoformat(),
        )

        key = self._state_key(state.execution_id)
        body = json.dumps(updated.to_dict(), default=str)

        try:
            response = self._s3_client.put_object(
                Bucket=self.bucket_name,
                Key=key,
                Body=body,
                ContentType="application/json",
                # Optimistic locking
                IfMatch=f'"{state.etag}"',
            )
            updated.etag = response.get("ETag", "").strip('"')
        except ClientError as e:
            if e.response["Error"]["Code"] == "PreconditionFailed":
                raise ConcurrentModificationError(
                    f"Execution {state.execution_id} was modified by another process"
                ) from e
            raise

        logger.debug(f"Updated execution {state.execution_id} -> {updated.current_state}")
        return updated

    def add_history_event(
        self,
        execution_id: str,
        state_name: str,
        event_type: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Add a history event for an execution.

        Args:
            execution_id: Execution ID
            state_name: State name for the event
            event_type: Type of event
            details: Optional event details
        """
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%f")
        event = HistoryEvent(
            timestamp=timestamp,
            state_name=state_name,
            event_type=event_type,
            details=details or {},
        )

        key = self._history_key(execution_id, timestamp, state_name)
        body = json.dumps(asdict(event), default=str)

        self._s3_client.put_object(
            Bucket=self.bucket_name,
            Key=key,
            Body=body,
            ContentType="application/json",
        )

    def get_history(self, execution_id: str, limit: int = 100) -> list[HistoryEvent]:
        """Get execution history.

        Args:
            execution_id: Execution ID
            limit: Maximum number of events to return

        Returns:
            List of history events, most recent first
        """
        prefix = f"{self.prefix}/{execution_id}/history/"

        paginator = self._s3_client.get_paginator("list_objects_v2")
        events = []

        for page in paginator.paginate(Bucket=self.bucket_name, Prefix=prefix):
            for obj in page.get("Contents", []):
                if len(events) >= limit:
                    break
                try:
                    response = self._s3_client.get_object(
                        Bucket=self.bucket_name, Key=obj["Key"]
                    )
                    data = json.loads(response["Body"].read().decode("utf-8"))
                    events.append(HistoryEvent(**data))
                except Exception as e:
                    logger.warning(f"Failed to read history event {obj['Key']}: {e}")

        # Sort by timestamp descending
        events.sort(key=lambda e: e.timestamp, reverse=True)
        return events[:limit]

    def store_callback_token(
        self,
        task_token: str,
        execution_id: str,
        state_name: str,
        expires_at: str | None = None,
    ) -> None:
        """Store a callback token for async task completion.

        Args:
            task_token: Unique task token
            execution_id: Associated execution ID
            state_name: State waiting for callback
            expires_at: Optional expiration timestamp
        """
        data = {
            "task_token": task_token,
            "execution_id": execution_id,
            "state_name": state_name,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": expires_at,
        }

        key = self._callback_key(task_token)
        body = json.dumps(data)

        self._s3_client.put_object(
            Bucket=self.bucket_name,
            Key=key,
            Body=body,
            ContentType="application/json",
        )

    def get_callback_token(self, task_token: str) -> dict[str, Any] | None:
        """Get callback token data.

        Args:
            task_token: Task token to look up

        Returns:
            Token data or None if not found
        """
        key = self._callback_key(task_token)

        try:
            response = self._s3_client.get_object(
                Bucket=self.bucket_name,
                Key=key,
            )
            return json.loads(response["Body"].read().decode("utf-8"))
        except ClientError as e:
            if e.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise

    def delete_callback_token(self, task_token: str) -> None:
        """Delete a callback token after use.

        Args:
            task_token: Task token to delete
        """
        key = self._callback_key(task_token)

        try:
            self._s3_client.delete_object(
                Bucket=self.bucket_name,
                Key=key,
            )
        except ClientError:
            pass  # Ignore if already deleted

    def list_executions(
        self,
        status: ExecutionStatus | None = None,
        limit: int = 100,
    ) -> list[ExecutionState]:
        """List executions.

        Args:
            status: Optional filter by status
            limit: Maximum number of executions to return

        Returns:
            List of execution states
        """
        prefix = f"{self.prefix}/"
        paginator = self._s3_client.get_paginator("list_objects_v2")
        executions = []
        seen_ids: set[str] = set()

        for page in paginator.paginate(Bucket=self.bucket_name, Prefix=prefix):
            for obj in page.get("Contents", []):
                if len(executions) >= limit:
                    break

                # Extract execution ID from key
                key = obj["Key"]
                if "/state.json" not in key:
                    continue

                parts = key.split("/")
                if len(parts) < 3:
                    continue

                exec_id = parts[1]
                if exec_id in seen_ids:
                    continue
                seen_ids.add(exec_id)

                state = self.get_execution(exec_id)
                if state:
                    if status is None or state.status == status:
                        executions.append(state)

        return executions

    # SDK-style methods for checkpoint-based durable execution

    def _checkpoints_key(self, execution_id: str) -> str:
        """Get S3 key for checkpoints."""
        return f"{self.prefix}/{execution_id}/checkpoints.json"

    def _execution_state_key(self, execution_id: str) -> str:
        """Get S3 key for SDK-style execution state."""
        return f"{self.prefix}/{execution_id}/sdk_state.json"

    def save_checkpoints(self, execution_id: str, checkpoints: list[dict]) -> None:
        """Save checkpoints for an execution.

        Args:
            execution_id: Execution ID
            checkpoints: List of checkpoint dictionaries
        """
        key = self._checkpoints_key(execution_id)
        body = json.dumps({"checkpoints": checkpoints, "updated_at": datetime.now(timezone.utc).isoformat()})

        self._s3_client.put_object(
            Bucket=self.bucket_name,
            Key=key,
            Body=body,
            ContentType="application/json",
        )

    def load_checkpoints(self, execution_id: str) -> list[dict]:
        """Load checkpoints for an execution.

        Args:
            execution_id: Execution ID

        Returns:
            List of checkpoint dictionaries
        """
        key = self._checkpoints_key(execution_id)

        try:
            response = self._s3_client.get_object(
                Bucket=self.bucket_name,
                Key=key,
            )
            data = json.loads(response["Body"].read().decode("utf-8"))
            return data.get("checkpoints", [])
        except ClientError as e:
            if e.response["Error"]["Code"] == "NoSuchKey":
                return []
            raise

    def save_execution_state(
        self,
        execution_id: str,
        status: str,
        input_data: Any = None,
        output_data: Any = None,
        error: dict | None = None,
        wait_until: str | None = None,
    ) -> None:
        """Save SDK-style execution state.

        Args:
            execution_id: Execution ID
            status: Current status (RUNNING, SUCCEEDED, FAILED, WAITING)
            input_data: Input data
            output_data: Output data (if completed)
            error: Error information (if failed)
            wait_until: Wait expiration time (if waiting)
        """
        key = self._execution_state_key(execution_id)

        data = {
            "execution_id": execution_id,
            "status": status,
            "input_data": input_data,
            "output_data": output_data,
            "error": error,
            "wait_until": wait_until,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        # Try to preserve created_at from existing state
        try:
            existing = self._s3_client.get_object(Bucket=self.bucket_name, Key=key)
            existing_data = json.loads(existing["Body"].read().decode("utf-8"))
            data["created_at"] = existing_data.get("created_at", data["created_at"])
        except ClientError:
            pass

        body = json.dumps(data, default=str)

        self._s3_client.put_object(
            Bucket=self.bucket_name,
            Key=key,
            Body=body,
            ContentType="application/json",
        )

    def get_execution_state(self, execution_id: str) -> dict | None:
        """Get SDK-style execution state.

        Args:
            execution_id: Execution ID

        Returns:
            Execution state dictionary or None
        """
        key = self._execution_state_key(execution_id)

        try:
            response = self._s3_client.get_object(
                Bucket=self.bucket_name,
                Key=key,
            )
            return json.loads(response["Body"].read().decode("utf-8"))
        except ClientError as e:
            if e.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise


class ConcurrentModificationError(Exception):
    """Raised when optimistic locking fails due to concurrent modification."""

    pass
