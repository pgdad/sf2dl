"""SF2DL Command Line Interface.

Provides commands for converting Step Functions to Durable Lambda.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import click

from sf2dl import __version__
from sf2dl.converter import convert_step_function, package_lambda


@click.group()
@click.version_option(version=__version__, prog_name="sf2dl")
def main() -> None:
    """SF2DL: Step Functions to Durable Lambda Converter.

    Convert AWS Step Functions definitions into single Lambda functions
    that maintain execution state durably in S3.
    """
    pass


@main.command()
@click.argument("definition", type=click.Path(exists=True, path_type=Path))
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Output directory for generated code (default: ./sf2dl_output)",
)
@click.option(
    "--no-validate",
    is_flag=True,
    default=False,
    help="Skip ASL validation",
)
def convert(definition: Path, output: Path | None, no_validate: bool) -> None:
    """Convert a Step Functions definition to a Durable Lambda.

    DEFINITION is the path to a Step Functions ASL JSON file.

    Example:
        sf2dl convert my-workflow.json -o ./output
    """
    try:
        output_dir = convert_step_function(
            definition, output_dir=output, validate=not no_validate
        )
        click.echo(f"Generated code in: {output_dir}")
        click.echo(f"  - handler.py: Lambda handler")
        click.echo(f"  - state_machine_config.json: State machine configuration")
        click.echo(f"  - requirements.txt: Python dependencies")
        click.echo()
        click.echo("Next steps:")
        click.echo(f"  1. Package: sf2dl package {output_dir}")
        click.echo(f"  2. Deploy:  sf2dl deploy {output_dir}/lambda.zip --stack-name my-workflow")
    except ValueError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    except Exception as e:
        click.echo(f"Unexpected error: {e}", err=True)
        sys.exit(1)


@main.command()
@click.argument("source_dir", type=click.Path(exists=True, path_type=Path))
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Output zip file path (default: SOURCE_DIR/lambda.zip)",
)
@click.option(
    "--no-deps",
    is_flag=True,
    default=False,
    help="Don't include pip dependencies in package",
)
def package(source_dir: Path, output: Path | None, no_deps: bool) -> None:
    """Create a Lambda deployment package.

    SOURCE_DIR is the directory containing generated code (from 'convert' command).

    Example:
        sf2dl package ./sf2dl_output -o lambda.zip
    """
    try:
        zip_path = package_lambda(source_dir, output, include_dependencies=not no_deps)
        click.echo(f"Created deployment package: {zip_path}")
        click.echo()
        click.echo("Next step:")
        click.echo(f"  sf2dl deploy {zip_path} --stack-name my-workflow")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@main.command()
@click.option(
    "--stack-name",
    required=True,
    help="CloudFormation stack name for infrastructure",
)
@click.option(
    "--bucket-name",
    default=None,
    help="S3 bucket name for state storage (default: sf2dl-state-{account}-{region})",
)
@click.option(
    "--region",
    default=None,
    help="AWS region (default: from AWS_REGION env var or us-east-2)",
)
@click.option(
    "--profile",
    default=None,
    help="AWS profile to use",
)
def deploy_infra(
    stack_name: str,
    bucket_name: str | None,
    region: str | None,
    profile: str | None,
) -> None:
    """Deploy SF2DL infrastructure (S3 bucket, IAM roles).

    Creates the CloudFormation stack with required AWS resources.

    Example:
        sf2dl deploy-infra --stack-name my-workflow-infra
    """
    import boto3

    # Set up AWS session
    session_kwargs = {}
    if profile:
        session_kwargs["profile_name"] = profile
    if region:
        session_kwargs["region_name"] = region

    session = boto3.Session(**session_kwargs)
    cf_client = session.client("cloudformation")
    sts_client = session.client("sts")

    # Get account ID and region
    account_id = sts_client.get_caller_identity()["Account"]
    actual_region = session.region_name or "us-east-2"

    if bucket_name is None:
        bucket_name = f"sf2dl-state-{account_id}-{actual_region}"

    # Load CloudFormation template
    template_path = Path(__file__).parent.parent.parent / "infra" / "cloudformation" / "durable-lambda-resources.yaml"
    if not template_path.exists():
        # Try package location
        import importlib.resources
        try:
            template_content = importlib.resources.read_text("sf2dl.infra", "durable-lambda-resources.yaml")
        except Exception:
            click.echo("Error: Could not find CloudFormation template", err=True)
            sys.exit(1)
    else:
        template_content = template_path.read_text()

    click.echo(f"Deploying infrastructure stack: {stack_name}")
    click.echo(f"  Region: {actual_region}")
    click.echo(f"  S3 Bucket: {bucket_name}")

    try:
        # Check if stack exists
        try:
            cf_client.describe_stacks(StackName=stack_name)
            # Stack exists - update it
            click.echo("Updating existing stack...")
            cf_client.update_stack(
                StackName=stack_name,
                TemplateBody=template_content,
                Parameters=[
                    {"ParameterKey": "StateBucketName", "ParameterValue": bucket_name},
                ],
                Capabilities=["CAPABILITY_IAM"],
            )
            waiter = cf_client.get_waiter("stack_update_complete")
        except cf_client.exceptions.ClientError as e:
            if "does not exist" in str(e):
                # Create new stack
                click.echo("Creating new stack...")
                cf_client.create_stack(
                    StackName=stack_name,
                    TemplateBody=template_content,
                    Parameters=[
                        {"ParameterKey": "StateBucketName", "ParameterValue": bucket_name},
                    ],
                    Capabilities=["CAPABILITY_IAM"],
                )
                waiter = cf_client.get_waiter("stack_create_complete")
            else:
                raise

        click.echo("Waiting for stack operation to complete...")
        waiter.wait(StackName=stack_name)

        # Get outputs
        response = cf_client.describe_stacks(StackName=stack_name)
        outputs = {o["OutputKey"]: o["OutputValue"] for o in response["Stacks"][0].get("Outputs", [])}

        click.echo()
        click.echo("Infrastructure deployed successfully!")
        click.echo()
        click.echo("Stack outputs:")
        for key, value in outputs.items():
            click.echo(f"  {key}: {value}")

        click.echo()
        click.echo("Set these environment variables for your Lambda:")
        click.echo(f"  SF2DL_STATE_BUCKET={bucket_name}")
        click.echo(f"  SF2DL_REGION={actual_region}")

    except Exception as e:
        click.echo(f"Error deploying infrastructure: {e}", err=True)
        sys.exit(1)


@main.command()
@click.argument("package_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--function-name",
    required=True,
    help="Lambda function name",
)
@click.option(
    "--role-arn",
    default=None,
    help="IAM role ARN for Lambda (uses stack output if not specified)",
)
@click.option(
    "--stack-name",
    default=None,
    help="CloudFormation stack name to get role from",
)
@click.option(
    "--bucket-name",
    default=None,
    help="S3 bucket for state storage",
)
@click.option(
    "--region",
    default=None,
    help="AWS region",
)
@click.option(
    "--profile",
    default=None,
    help="AWS profile to use",
)
@click.option(
    "--memory",
    default=256,
    help="Lambda memory size in MB (default: 256)",
)
@click.option(
    "--timeout",
    default=900,
    help="Lambda timeout in seconds (default: 900)",
)
def deploy(
    package_path: Path,
    function_name: str,
    role_arn: str | None,
    stack_name: str | None,
    bucket_name: str | None,
    region: str | None,
    profile: str | None,
    memory: int,
    timeout: int,
) -> None:
    """Deploy a Durable Lambda function.

    PACKAGE_PATH is the path to the deployment zip file.

    Example:
        sf2dl deploy lambda.zip --function-name my-workflow --stack-name my-infra
    """
    import boto3

    # Set up AWS session
    session_kwargs = {}
    if profile:
        session_kwargs["profile_name"] = profile
    if region:
        session_kwargs["region_name"] = region

    session = boto3.Session(**session_kwargs)
    lambda_client = session.client("lambda")
    actual_region = session.region_name or "us-east-2"

    # Get role ARN from stack if not provided
    if role_arn is None and stack_name:
        cf_client = session.client("cloudformation")
        response = cf_client.describe_stacks(StackName=stack_name)
        outputs = {o["OutputKey"]: o["OutputValue"] for o in response["Stacks"][0].get("Outputs", [])}
        role_arn = outputs.get("LambdaRoleArn")
        if bucket_name is None:
            bucket_name = outputs.get("StateBucketName")

    if role_arn is None:
        click.echo("Error: --role-arn or --stack-name required", err=True)
        sys.exit(1)

    # Read package
    with open(package_path, "rb") as f:
        zip_content = f.read()

    click.echo(f"Deploying Lambda function: {function_name}")
    click.echo(f"  Region: {actual_region}")
    click.echo(f"  Role: {role_arn}")

    environment = {
        "Variables": {
            "SF2DL_REGION": actual_region,
        }
    }
    if bucket_name:
        environment["Variables"]["SF2DL_STATE_BUCKET"] = bucket_name

    try:
        # Check if function exists
        try:
            lambda_client.get_function(FunctionName=function_name)
            # Update existing function
            click.echo("Updating existing function...")
            lambda_client.update_function_code(
                FunctionName=function_name,
                ZipFile=zip_content,
            )
            lambda_client.update_function_configuration(
                FunctionName=function_name,
                Role=role_arn,
                Handler="handler.handler",
                Runtime="python3.12",  # Use 3.12 until 3.14 is available
                MemorySize=memory,
                Timeout=timeout,
                Environment=environment,
            )
        except lambda_client.exceptions.ResourceNotFoundException:
            # Create new function
            click.echo("Creating new function...")
            lambda_client.create_function(
                FunctionName=function_name,
                Runtime="python3.12",  # Use 3.12 until 3.14 is available
                Role=role_arn,
                Handler="handler.handler",
                Code={"ZipFile": zip_content},
                MemorySize=memory,
                Timeout=timeout,
                Environment=environment,
            )

        click.echo()
        click.echo(f"Lambda function deployed: {function_name}")
        click.echo()
        click.echo("Test your function:")
        click.echo(f'  aws lambda invoke --function-name {function_name} \\')
        click.echo(f'    --payload \'{{"action": "start", "input": {{}}}}\' \\')
        click.echo(f"    --profile {profile or 'default'} --region {actual_region} \\")
        click.echo(f"    response.json && cat response.json")

    except Exception as e:
        click.echo(f"Error deploying function: {e}", err=True)
        sys.exit(1)


@main.command(name="all")
@click.argument("definition", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--stack-name",
    required=True,
    help="CloudFormation stack name",
)
@click.option(
    "--function-name",
    default=None,
    help="Lambda function name (default: derived from stack name)",
)
@click.option(
    "--region",
    default=None,
    help="AWS region",
)
@click.option(
    "--profile",
    default=None,
    help="AWS profile to use",
)
def deploy_all(
    definition: Path,
    stack_name: str,
    function_name: str | None,
    region: str | None,
    profile: str | None,
) -> None:
    """Convert, package, and deploy in one command.

    DEFINITION is the path to a Step Functions ASL JSON file.

    Example:
        sf2dl all my-workflow.json --stack-name my-workflow
    """
    import tempfile

    if function_name is None:
        function_name = f"{stack_name}-lambda"

    click.echo("=== Step 1: Convert ===")
    with tempfile.TemporaryDirectory() as temp_dir:
        output_dir = Path(temp_dir) / "output"

        # Convert
        ctx = click.Context(convert)
        ctx.invoke(convert, definition=definition, output=output_dir, no_validate=False)

        click.echo()
        click.echo("=== Step 2: Package ===")

        # Package
        package_path = output_dir / "lambda.zip"
        ctx = click.Context(package)
        ctx.invoke(package, source_dir=output_dir, output=package_path, no_deps=False)

        click.echo()
        click.echo("=== Step 3: Deploy Infrastructure ===")

        # Deploy infra
        ctx = click.Context(deploy_infra)
        ctx.invoke(deploy_infra, stack_name=f"{stack_name}-infra", bucket_name=None, region=region, profile=profile)

        click.echo()
        click.echo("=== Step 4: Deploy Lambda ===")

        # Deploy Lambda
        ctx = click.Context(deploy)
        ctx.invoke(
            deploy,
            package_path=package_path,
            function_name=function_name,
            role_arn=None,
            stack_name=f"{stack_name}-infra",
            bucket_name=None,
            region=region,
            profile=profile,
            memory=256,
            timeout=900,
        )

    click.echo()
    click.echo("=== Deployment Complete ===")


if __name__ == "__main__":
    main()
