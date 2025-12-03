"""Bundler for creating Lambda deployment packages.

Creates zip files containing the generated handler and durable runtime.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def create_deployment_package(
    source_dir: Path,
    output_path: Path,
    include_dependencies: bool = True,
) -> Path:
    """Create a Lambda deployment package.

    Args:
        source_dir: Directory containing generated handler code
        output_path: Path for output zip file
        include_dependencies: Whether to include pip dependencies

    Returns:
        Path to created zip file
    """
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        package_dir = temp_path / "package"
        package_dir.mkdir()

        # Copy generated handler code
        for item in source_dir.iterdir():
            if item.is_file():
                shutil.copy2(item, package_dir / item.name)

        # Copy durable_runtime package
        runtime_src = _find_runtime_package()
        if runtime_src:
            shutil.copytree(
                runtime_src,
                package_dir / "durable_runtime",
                dirs_exist_ok=True,
            )

        # Install dependencies if requested
        if include_dependencies:
            requirements_file = source_dir / "requirements.txt"
            if requirements_file.exists():
                _install_dependencies(requirements_file, package_dir)

        # Create zip file
        output_path.parent.mkdir(parents=True, exist_ok=True)
        _create_zip(package_dir, output_path)

    return output_path


def _find_runtime_package() -> Path | None:
    """Find the durable_runtime package source."""
    # Check relative to this file (when installed as package)
    this_dir = Path(__file__).parent.parent.parent
    runtime_path = this_dir / "durable_runtime"
    if runtime_path.exists():
        return runtime_path

    # Check in common development locations
    for base in [Path.cwd(), Path.cwd().parent]:
        for subpath in ["src/durable_runtime", "durable_runtime"]:
            path = base / subpath
            if path.exists():
                return path

    return None


def _install_dependencies(requirements_file: Path, target_dir: Path) -> None:
    """Install pip dependencies to target directory.

    Args:
        requirements_file: Path to requirements.txt
        target_dir: Directory to install packages to
    """
    # Use pip to install to target directory
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "-r",
            str(requirements_file),
            "-t",
            str(target_dir),
            "--quiet",
            "--disable-pip-version-check",
        ],
        check=True,
        capture_output=True,
    )

    # Clean up unnecessary files
    for pattern in ["*.dist-info", "*.egg-info", "__pycache__"]:
        for path in target_dir.rglob(pattern):
            if path.is_dir():
                shutil.rmtree(path)


def _create_zip(source_dir: Path, output_path: Path) -> None:
    """Create a zip file from directory contents.

    Args:
        source_dir: Directory to zip
        output_path: Output zip file path
    """
    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(source_dir):
            # Skip __pycache__ directories
            dirs[:] = [d for d in dirs if d != "__pycache__"]

            for file in files:
                if file.endswith(".pyc"):
                    continue

                file_path = Path(root) / file
                arc_name = file_path.relative_to(source_dir)
                zf.write(file_path, arc_name)
