"""SF2DL Demo: Durable Lambda Handler with AWS SDK-style decorators.

This handler demonstrates the durable execution pattern using decorators
similar to the AWS Durable Execution SDK. It processes orders with:
- Checkpointed steps for durability
- Wait states that pause without consuming compute
- Automatic replay on resumption
"""

import logging
import os
from datetime import datetime, timezone

from durable_runtime import (
    durable_execution,
    durable_step,
    Duration,
    DurableContext,
    StepContext,
)

# Configure logging
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)


@durable_step
def validate_order(step_context: StepContext, order_id: str, amount: float) -> dict:
    """Validate the order - this step is checkpointed."""
    step_context.logger.info(f"Validating order {order_id} for amount {amount}")
    return {
        "orderId": order_id,
        "amount": amount,
        "validated": True,
        "validatedAt": datetime.now(timezone.utc).isoformat(),
    }


@durable_step
def classify_order(step_context: StepContext, order_data: dict) -> dict:
    """Classify order by tier based on amount."""
    amount = order_data["amount"]
    step_context.logger.info(f"Classifying order with amount {amount}")

    if amount > 1000:
        tier = "high-value"
        discount = 0.15
        priority = "expedited"
    elif amount > 100:
        tier = "standard"
        discount = 0.05
        priority = "normal"
    else:
        tier = "small"
        discount = 0
        priority = "normal"

    return {
        **order_data,
        "tier": tier,
        "discount": discount,
        "priority": priority,
    }


@durable_step
def approve_order(step_context: StepContext, order_data: dict) -> dict:
    """Approve high-value orders after wait."""
    step_context.logger.info(f"Approving high-value order {order_data['orderId']}")
    return {
        **order_data,
        "approved": True,
        "approvedAt": datetime.now(timezone.utc).isoformat(),
    }


@durable_step
def calculate_final(step_context: StepContext, order_data: dict) -> dict:
    """Calculate final order details."""
    step_context.logger.info(f"Calculating final for order {order_data['orderId']}")

    original_amount = order_data["amount"]
    discount = order_data["discount"]
    final_amount = original_amount * (1 - discount)

    return {
        "orderId": order_data["orderId"],
        "originalAmount": original_amount,
        "finalAmount": round(final_amount, 2),
        "tier": order_data["tier"],
        "discount": discount,
        "priority": order_data["priority"],
        "approved": order_data.get("approved", False),
        "status": "processed",
    }


@durable_execution
def handler(event: dict, context: DurableContext) -> dict:
    """Lambda handler with durable execution.

    Uses the @durable_execution decorator to enable checkpoint-and-replay
    execution patterns. Each context.step() call creates a checkpoint,
    and context.wait() pauses execution without consuming compute.

    Args:
        event: Input event with orderId and amount
        context: DurableContext for durable operations

    Returns:
        Processed order result
    """
    order_id = event.get("orderId", "unknown")
    amount = event.get("amount", 0)

    context.logger.info(f"Processing order {order_id} with amount {amount}")

    # Step 1: Validate order (checkpointed)
    validation_result = context.step(
        validate_order(order_id, amount),
        name="validate_order"
    )

    # Step 2: Classify order (checkpointed)
    classification_result = context.step(
        classify_order(validation_result),
        name="classify_order"
    )

    # Step 3: Handle based on tier
    if classification_result["tier"] == "high-value":
        # High-value orders require approval wait
        context.logger.info("High-value order detected, waiting for approval")

        # Wait for 10 seconds (simulates manager approval time)
        # In production, this could be hours/days without compute charges
        context.wait(Duration.from_seconds(10))

        # Approve after wait (checkpointed)
        approved_result = context.step(
            approve_order(classification_result),
            name="approve_order"
        )
        order_data = approved_result
    else:
        # Standard/small orders just wait for processing
        context.logger.info(f"{classification_result['tier']} order, waiting for processing")

        # Wait for 5 seconds (simulates payment processing)
        context.wait(Duration.from_seconds(5))

        order_data = classification_result

    # Step 4: Calculate final (checkpointed)
    final_result = context.step(
        calculate_final(order_data),
        name="calculate_final"
    )

    context.logger.info(f"Order {order_id} processed successfully")
    return final_result


# Allow running locally for testing
if __name__ == "__main__":
    import json
    import sys

    # For local testing, mock the S3 state store
    os.environ.setdefault("SF2DL_STATE_BUCKET", "test-bucket")

    if len(sys.argv) > 1:
        event = json.loads(sys.argv[1])
    else:
        event = {"orderId": "TEST-001", "amount": 1500}

    print(f"Input: {json.dumps(event, indent=2)}")

    try:
        result = handler(event, None)
        print(f"Result: {json.dumps(result, indent=2, default=str)}")
    except Exception as e:
        print(f"Error: {e}")
