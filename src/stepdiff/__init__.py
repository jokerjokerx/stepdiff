"""STEP-Diff: headless STEP assembly semantic and geometric diff for CAD CI."""

from .models import SCHEMA_VERSION, TOOL_NAME, TOOL_VERSION

__all__ = ["SCHEMA_VERSION", "TOOL_NAME", "TOOL_VERSION", "__version__"]
__version__ = TOOL_VERSION
