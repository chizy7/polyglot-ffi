"""
Polyglot FFI - Automatic FFI bindings generator for polyglot projects.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("polyglot-ffi")
except PackageNotFoundError:
    __version__ = "0.5.2"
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
