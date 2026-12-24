"""skilldisclose: offline commercial-transparency heuristics for Agent skill Markdown."""

from .core import VERSION, InputError, scan_markdown, scan_paths

__all__ = ["VERSION", "InputError", "scan_markdown", "scan_paths"]
__version__ = VERSION
