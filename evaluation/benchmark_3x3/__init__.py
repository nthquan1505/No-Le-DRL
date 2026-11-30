"""Isolated 3x3 benchmark framework package wrapper."""

from pathlib import Path

VERSION_FILE = Path(__file__).resolve().parent / "VERSION"
__version__ = VERSION_FILE.read_text(encoding="utf-8").strip() if VERSION_FILE.exists() else "1.0.0"
