"""Core modules for the isolated 3x3 HCMUS DRL classification benchmark."""

from pathlib import Path

_VERSION_PATH = Path(__file__).resolve().parent.parent / "VERSION"
__version__ = _VERSION_PATH.read_text(encoding="utf-8").strip() if _VERSION_PATH.exists() else "1.0.0"

__all__ = ["__version__"]
