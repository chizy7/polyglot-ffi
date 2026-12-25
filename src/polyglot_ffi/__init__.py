"""
Polyglot FFI - Automatic FFI bindings generator for polyglot projects.
"""

# The one place the version is written: pyproject.toml and the CLI read it from here
__version__ = "0.6.1"
__author__ = "Chizaram Chibueze"
__license__ = "MIT"

from polyglot_ffi.ir.types import IRFunction, IRModule, IRType
from polyglot_ffi.parsers.ocaml import parse_mli_file, parse_mli_string

__all__ = [
    "__version__",
    "parse_mli_file",
    "parse_mli_string",
    "IRModule",
    "IRFunction",
    "IRType",
]
