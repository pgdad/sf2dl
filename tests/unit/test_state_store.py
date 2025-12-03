"""Tests for S3 state store with mocked AWS."""

import json
import os
import pytest
from unittest.mock import patch, MagicMock

import boto3
from moto import mock_aws

from durable_runtime.state_store import (
    S3StateStore,
    ExecutionState,
    ExecutionStatus,
    ConcurrentModificationError,
)


@pytest.fixture
def aws_credentials():
    """Mock AWS credentials for moto."""
    os.environ["AWS_ACCESS_KEY_ID"] = "testing"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
    os.environ["AWS_SECURITY_TOKEN"] = "testing"
    os.environ["AWS_SESSION_TOKEN"] = "testing"
    os.environ["AWS_DEFAULT_REGION"] = "us-east-2"


@pytest.fixture
def s3_bucket(aws_credentials):
    """Create a mock S3 bucket."""
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-2")
        s3.create_bucket(
            Bucket="test-state-bucket",
            CreateBucketConfiguration={"LocationConstraint": "us-east-2"}
        )
        yield "test-state-bucket"


@pytest.fixture
def state_store(s3_bucket):
    """Create a state store with mocked S3."""
    return S3StateStore(
        bucket_name=s3_bucket,
        region="us-east-2",
    )


class TestExecutionLifecycle:
    """Test execution creation, retrieval, and updates."""

    def test_create_execution(self, state_store):
        """Test creating a new execution."""
        state = state_store.create_execution(
            input_data={"key": "value"},
            start_state="InitialState",
        )

        assert state.execution_id.startswith("exec-")
        assert state.current_state == "InitialState"
        assert state.status == ExecutionStatus.RUNNING
        assert state.input_data == {"key": "value"}
        assert state.etag is not None

    def test_create_execution_with_custom_id(self, state_store):
        """Test creating execution with custom ID."""
        state = state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="custom-exec-id",
        )

        assert state.execution_id == "custom-exec-id"

    def test_create_duplicate_execution_fails(self, state_store):
        """Test that creating duplicate execution fails."""
        state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="duplicate-id",
        )

        with pytest.raises(ValueError, match="already exists"):
            state_store.create_execution(
                input_data={},
                start_state="Start",
                execution_id="duplicate-id",
            )

    def test_get_execution(self, state_store):
        """Test retrieving an execution."""
        created = state_store.create_execution(
            input_data={"test": True},
            start_state="TestState",
            execution_id="get-test",
        )

        retrieved = state_store.get_execution("get-test")

        assert retrieved is not None
        assert retrieved.execution_id == "get-test"
        assert retrieved.current_state == "TestState"
        assert retrieved.input_data == {"test": True}
        assert retrieved.etag is not None

    def test_get_nonexistent_execution(self, state_store):
        """Test retrieving non-existent execution returns None."""
        result = state_store.get_execution("nonexistent-id")
        assert result is None

    def test_update_execution_state(self, state_store):
        """Test updating execution state."""
        state = state_store.create_execution(
            input_data={},
            start_state="State1",
            execution_id="update-test",
        )

        updated = state_store.update_execution(
            state,
            new_state_name="State2",
        )

        assert updated.current_state == "State2"
        assert updated.etag != state.etag

    def test_update_execution_status(self, state_store):
        """Test updating execution status."""
        state = state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="status-test",
        )

        updated = state_store.update_execution(
            state,
            new_status=ExecutionStatus.SUCCEEDED,
            output_data={"result": "success"},
        )

        assert updated.status == ExecutionStatus.SUCCEEDED
        assert updated.output_data == {"result": "success"}

    def test_update_execution_state_data(self, state_store):
        """Test updating state data is merged."""
        state = state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="state-data-test",
        )

        updated1 = state_store.update_execution(
            state,
            state_data={"key1": "value1"},
        )

        updated2 = state_store.update_execution(
            updated1,
            state_data={"key2": "value2"},
        )

        assert updated2.state_data["key1"] == "value1"
        assert updated2.state_data["key2"] == "value2"

    def test_update_execution_with_error(self, state_store):
        """Test updating execution with error."""
        state = state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="error-test",
        )

        updated = state_store.update_execution(
            state,
            new_status=ExecutionStatus.FAILED,
            error={"Error": "TestError", "Cause": "Test cause"},
        )

        assert updated.status == ExecutionStatus.FAILED
        assert updated.error["Error"] == "TestError"


class TestOptimisticLocking:
    """Test optimistic locking with ETags."""

    def test_concurrent_update_fails(self, state_store):
        """Test that concurrent updates fail with stale etag."""
        # Create execution
        state = state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="concurrent-test",
        )

        # Simulate another process updating
        state_store.update_execution(
            state,
            new_state_name="State2",
        )

        # Try to update with stale etag
        with pytest.raises(ConcurrentModificationError):
            state_store.update_execution(
                state,  # Has old etag
                new_state_name="State3",
            )

    def test_update_without_etag_fails(self, state_store):
        """Test that update without etag fails."""
        state = ExecutionState(
            execution_id="no-etag-test",
            current_state="Start",
            status=ExecutionStatus.RUNNING,
            input_data={},
            etag=None,  # No etag
        )

        with pytest.raises(ValueError, match="without etag"):
            state_store.update_execution(
                state,
                new_state_name="State2",
            )


class TestHistoryEvents:
    """Test execution history recording."""

    def test_add_history_event(self, state_store):
        """Test adding history event."""
        state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="history-test",
        )

        state_store.add_history_event(
            execution_id="history-test",
            state_name="Start",
            event_type="STATE_ENTERED",
            details={"input": {"test": True}},
        )

        history = state_store.get_history("history-test")
        assert len(history) == 1
        assert history[0].state_name == "Start"
        assert history[0].event_type == "STATE_ENTERED"

    def test_history_ordering(self, state_store):
        """Test history events are ordered by timestamp."""
        state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="history-order-test",
        )

        # Add multiple events
        for i, state in enumerate(["State1", "State2", "State3"]):
            state_store.add_history_event(
                execution_id="history-order-test",
                state_name=state,
                event_type="STATE_ENTERED",
            )

        history = state_store.get_history("history-order-test")

        # Most recent should be first
        assert history[0].state_name == "State3"

    def test_history_limit(self, state_store):
        """Test history respects limit parameter."""
        state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="history-limit-test",
        )

        # Add many events
        for i in range(20):
            state_store.add_history_event(
                execution_id="history-limit-test",
                state_name=f"State{i}",
                event_type="STATE_ENTERED",
            )

        history = state_store.get_history("history-limit-test", limit=5)
        assert len(history) == 5


class TestCallbackTokens:
    """Test callback token storage."""

    def test_store_callback_token(self, state_store):
        """Test storing callback token."""
        state_store.store_callback_token(
            task_token="token-123",
            execution_id="exec-456",
            state_name="WaitForCallback",
        )

        token_data = state_store.get_callback_token("token-123")

        assert token_data is not None
        assert token_data["task_token"] == "token-123"
        assert token_data["execution_id"] == "exec-456"
        assert token_data["state_name"] == "WaitForCallback"

    def test_get_nonexistent_token(self, state_store):
        """Test getting non-existent token returns None."""
        result = state_store.get_callback_token("nonexistent-token")
        assert result is None

    def test_delete_callback_token(self, state_store):
        """Test deleting callback token."""
        state_store.store_callback_token(
            task_token="delete-token",
            execution_id="exec-789",
            state_name="TestState",
        )

        # Verify it exists
        assert state_store.get_callback_token("delete-token") is not None

        # Delete it
        state_store.delete_callback_token("delete-token")

        # Verify it's gone
        assert state_store.get_callback_token("delete-token") is None

    def test_delete_nonexistent_token_no_error(self, state_store):
        """Test deleting non-existent token doesn't raise error."""
        # Should not raise
        state_store.delete_callback_token("nonexistent-token")


class TestListExecutions:
    """Test listing executions."""

    def test_list_all_executions(self, state_store):
        """Test listing all executions."""
        # Create several executions
        for i in range(5):
            state_store.create_execution(
                input_data={"index": i},
                start_state="Start",
                execution_id=f"list-test-{i}",
            )

        executions = state_store.list_executions()
        assert len(executions) == 5

    def test_list_executions_by_status(self, state_store):
        """Test listing executions filtered by status."""
        # Create executions with different statuses
        exec1 = state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="status-running",
        )

        exec2 = state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="status-succeeded",
        )
        state_store.update_execution(exec2, new_status=ExecutionStatus.SUCCEEDED)

        exec3 = state_store.create_execution(
            input_data={},
            start_state="Start",
            execution_id="status-failed",
        )
        state_store.update_execution(exec3, new_status=ExecutionStatus.FAILED)

        # Filter by status
        running = state_store.list_executions(status=ExecutionStatus.RUNNING)
        succeeded = state_store.list_executions(status=ExecutionStatus.SUCCEEDED)
        failed = state_store.list_executions(status=ExecutionStatus.FAILED)

        assert len(running) == 1
        assert len(succeeded) == 1
        assert len(failed) == 1

    def test_list_executions_with_limit(self, state_store):
        """Test list executions respects limit."""
        for i in range(10):
            state_store.create_execution(
                input_data={},
                start_state="Start",
                execution_id=f"limit-test-{i}",
            )

        executions = state_store.list_executions(limit=5)
        assert len(executions) == 5


class TestExecutionState:
    """Test ExecutionState dataclass."""

    def test_to_dict(self):
        """Test serialization to dict."""
        state = ExecutionState(
            execution_id="test-123",
            current_state="TestState",
            status=ExecutionStatus.RUNNING,
            input_data={"input": True},
            output_data={"output": True},
            state_data={"extra": "data"},
            etag="abc123",
        )

        d = state.to_dict()

        assert d["execution_id"] == "test-123"
        assert d["status"] == "RUNNING"
        assert "etag" not in d  # etag shouldn't be serialized

    def test_from_dict(self):
        """Test deserialization from dict."""
        d = {
            "execution_id": "test-456",
            "current_state": "State1",
            "status": "SUCCEEDED",
            "input_data": {"test": True},
            "output_data": {"result": "ok"},
            "state_data": {},
            "created_at": "2025-01-01T00:00:00Z",
            "updated_at": "2025-01-01T00:01:00Z",
            "error": None,
        }

        state = ExecutionState.from_dict(d, etag="xyz789")

        assert state.execution_id == "test-456"
        assert state.status == ExecutionStatus.SUCCEEDED
        assert state.etag == "xyz789"


class TestEnvironmentConfiguration:
    """Test environment variable configuration."""

    def test_bucket_from_env(self, aws_credentials):
        """Test bucket name from environment variable."""
        with mock_aws():
            s3 = boto3.client("s3", region_name="us-east-2")
            s3.create_bucket(
                Bucket="env-bucket",
                CreateBucketConfiguration={"LocationConstraint": "us-east-2"}
            )

            os.environ["SF2DL_STATE_BUCKET"] = "env-bucket"
            try:
                store = S3StateStore(region="us-east-2")
                assert store.bucket_name == "env-bucket"
            finally:
                del os.environ["SF2DL_STATE_BUCKET"]

    def test_region_from_env(self, s3_bucket):
        """Test region from environment variable."""
        os.environ["SF2DL_REGION"] = "us-west-2"
        try:
            store = S3StateStore(bucket_name=s3_bucket)
            assert store.region == "us-west-2"
        finally:
            del os.environ["SF2DL_REGION"]

    def test_missing_bucket_raises_error(self, aws_credentials):
        """Test error when bucket not configured."""
        # Remove any env vars
        for key in ["SF2DL_STATE_BUCKET"]:
            os.environ.pop(key, None)

        with pytest.raises(ValueError, match="bucket name must be provided"):
            S3StateStore(region="us-east-2")
