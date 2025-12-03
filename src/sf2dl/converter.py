"""Main converter module for SF2DL.

Orchestrates the conversion from Step Functions ASL to Durable Lambda.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sf2dl.parser import parse_asl, validate_state_machine
from sf2dl.codegen import CodeGenerator
from sf2dl.packager import create_deployment_package


def convert_step_function(
    source: str | Path | dict[str, Any],
    output_dir: Path | None = None,
    validate: bool = True,
) -> Path:
    """Convert a Step Functions definition to a Durable Lambda.

    Args:
        source: ASL definition (file path, JSON string, or dict)
        output_dir: Output directory for generated code (default: ./sf2dl_output)
        validate: Whether to validate the ASL definition

    Returns:
        Path to the output directory

    Raises:
        ValueError: If ASL is invalid and validation is enabled
    """
    # Parse ASL
    state_machine = parse_asl(source)

    # Validate if requested
    if validate:
        result = validate_state_machine(state_machine)
        if not result.valid:
            error_messages = "\n".join(f"  - {e.path}: {e.message}" for e in result.errors)
            raise ValueError(f"Invalid Step Functions definition:\n{error_messages}")

        # Log warnings
        for warning in result.warnings:
            print(f"Warning: {warning.path}: {warning.message}")

    # Generate code
    if output_dir is None:
        output_dir = Path("./sf2dl_output")

    generator = CodeGenerator()
    generator.generate(state_machine, output_dir)

    return output_dir


def package_lambda(
    source_dir: Path,
    output_path: Path | None = None,
    include_dependencies: bool = True,
) -> Path:
    """Create a Lambda deployment package from generated code.

    Args:
        source_dir: Directory containing generated code
        output_path: Output zip file path (default: source_dir/lambda.zip)
        include_dependencies: Whether to include pip dependencies

    Returns:
        Path to created zip file
    """
    if output_path is None:
        output_path = source_dir / "lambda.zip"

    return create_deployment_package(source_dir, output_path, include_dependencies)
