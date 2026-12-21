"""
Python wrapper generator.

Generates Python wrapper code with support for:
- Primitive types (string, int, float, bool, unit)
- Option types (Optional[T])
- List types (List[T])
- Tuple types (Tuple[T1, T2, ...])
- Custom types (records, variants)
"""

import builtins
import keyword
import re

from polyglot_ffi.generators import marshal
from polyglot_ffi.ir.types import IRFunction, IRModule, IRParameter, IRType, TypeKind
from polyglot_ffi.utils.naming import sanitize_module_name

# Support code copied into every generated module. It converts Python values to
# and from the layout described in marshal.py, driven by a type descriptor such
# as ("list", ("tuple", ("int",), ("string",))).
RUNTIME = f'''
# --- Marshaling runtime -------------------------------------------------------
# A slot holds one value: int, bool and unit in .i, float in .d, a pointer in .p.

# Private names for the builtins used below, so that an OCaml function called
# "range", "len" or "list" cannot shadow them.
_isinstance, _len, _list, _tuple, _range = isinstance, len, list, tuple, range
_enumerate, _float, _type, _bool, _int, _str = enumerate, float, type, bool, int, str
_bytes, _bytearray, _chr, _ord = bytes, bytearray, chr, ord


class _Slot(ctypes.Union):
    _fields_ = [("i", ctypes.c_int64), ("d", ctypes.c_double), ("p", ctypes.c_void_p)]


_SLOT_SIZE = ctypes.sizeof(_Slot)
# Smallest and largest value of each OCaml integer type. int is 63 bits wide.
_INT_RANGES = {marshal.INT_RANGES!r}


def _check_int(value, kind="int"):
    """Reject values that are not ints or do not fit in the OCaml integer type."""
    if _isinstance(value, _bool) or not _isinstance(value, _int):
        raise TypeError(f"expected int, got {{_type(value).__name__}}")
    low, high = _INT_RANGES[kind]
    if not low <= value <= high:
        bits = " (63 bits)" if kind == "int" else ""
        raise OverflowError(f"{{value}} does not fit in an OCaml {{kind}}{{bits}}")
    return value


def _check_float(value):
    """Reject values that are not numbers; an int is converted."""
    if _isinstance(value, _bool) or not _isinstance(value, (_int, _float)):
        raise TypeError(f"expected float, got {{_type(value).__name__}}")
    return _float(value)


def _check_bool(value):
    """Reject values that are not bools."""
    if not _isinstance(value, _bool):
        raise TypeError(f"expected bool, got {{_type(value).__name__}}")
    return value


def _char_code(value):
    """The code of a one-character string, for an OCaml char (one byte)."""
    if not _isinstance(value, _str):
        raise TypeError(f"expected a one-character str, got {{_type(value).__name__}}")
    if _len(value) != 1 or _ord(value) > 255:
        raise ValueError(f"expected one character in the range 0-255, got {{value!r}}")
    return _ord(value)


def _check_error():
    """Raise if the call that just returned reported an error."""
    address = _lib.polyglot_take_error()
    if address:
        message = ctypes.string_at(address).decode("utf-8", "replace")
        _lib.polyglot_free_error(address)
        raise RuntimeError(message)


_handle_lock = threading.RLock()


class _Handle:
    """Reference to an OCaml value, which stays alive as long as this object does.

    Handles are returned by the functions in this module and cannot be created
    from Python. The reference is dropped when the object is garbage collected,
    or earlier by calling close().
    """

    __slots__ = ("_ptr", "_uses", "_closed")

    def __init__(self, *args, **kwargs):
        raise TypeError(f"{{_type(self).__name__}} values are created by OCaml functions")

    @classmethod
    def _wrap(cls, address):
        handle = object.__new__(cls)
        handle._ptr = address
        handle._uses = 0  # calls in progress that were given the address
        handle._closed = False
        return handle

    def _pin(self):
        """Return the address for one call. It stays valid until _unpin()."""
        with _handle_lock:
            if self._closed:
                raise ValueError(f"{{_type(self).__name__}} handle is closed")
            self._uses += 1
            return self._ptr

    def _unpin(self):
        with _handle_lock:
            self._uses -= 1
            address = self._take()
        if address:
            _lib.polyglot_release_handle(address)

    def _take(self):
        """The address to release, once the handle is closed and no call uses it."""
        if self._closed and self._uses == 0:
            address, self._ptr = self._ptr, None
            return address
        return None

    def close(self):
        """Drop the reference. The handle cannot be passed to a function afterwards.

        If another thread is in a call that uses the handle, the OCaml value is
        released when that call returns.
        """
        with _handle_lock:
            self._closed = True
            address = self._take()
        if address:
            _lib.polyglot_release_handle(address)

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass  # never fully created, or the interpreter is shutting down

    def __repr__(self):
        state = "closed" if self._closed else f"0x{{self._ptr:x}}"
        return f"<{{_type(self).__name__}} handle {{state}}>"


def _unpin(keep):
    """End the use of every handle that was passed to a call."""
    for item in keep:
        if _isinstance(item, _Handle):
            item._unpin()


def _to_slot(desc, value, slot, keep):
    """Store a Python value in a slot. Buffers and handles it uses are added to keep."""
    kind = desc[0]
    if kind in _INT_RANGES:
        slot.i = _check_int(value, kind)
    elif kind == "char":
        slot.i = _char_code(value)
    elif kind == "bool":
        slot.i = 1 if _check_bool(value) else 0
    elif kind == "float":
        slot.d = _check_float(value)
    elif kind == "unit":
        slot.i = 0
    else:
        slot.p = _to_ptr(desc, value, keep)


def _to_ptr(desc, value, keep):
    """Build the C representation of a value and return its address."""
    kind = desc[0]
    if kind == "handle":
        if not _isinstance(value, desc[1]):
            expected = desc[1].__name__
            raise TypeError(f"expected {{expected}}, got {{_type(value).__name__}}")
        # Pinned, and referenced from keep, until the call returns: the handle
        # can then be neither released by close() nor garbage collected
        address = value._pin()
        keep.append(value)
        return address
    if kind == "string":
        if not _isinstance(value, _str):
            raise TypeError(f"expected str, got {{_type(value).__name__}}")
        # Bytes that were not valid UTF-8 when read from OCaml go back unchanged
        data = value.encode("utf-8", "surrogateescape")
        buf = ctypes.create_string_buffer(struct.pack("=q", _len(data)) + data, _len(data) + 9)
    elif kind == "bytes":
        if not _isinstance(value, (_bytes, _bytearray)):
            raise TypeError(f"expected bytes, got {{_type(value).__name__}}")
        data = _bytes(value)
        buf = ctypes.create_string_buffer(struct.pack("=q", _len(data)) + data, _len(data) + 9)
    elif kind == "option":
        if value is None:
            return None
        buf = _Slot()
        _to_slot(desc[1], value, buf, keep)
    elif kind == "list":
        items = _list(value)
        buf = (_Slot * (_len(items) + 1))()
        buf[0].i = _len(items)
        for index, item in _enumerate(items):
            _to_slot(desc[1], item, buf[index + 1], keep)
    elif kind == "tuple":
        if _len(value) != _len(desc) - 1:
            raise TypeError(f"expected a tuple of {{_len(desc) - 1}} elements, got {{_len(value)}}")
        buf = (_Slot * _len(value))()
        for index, item in _enumerate(value):
            _to_slot(desc[index + 1], item, buf[index], keep)
    else:
        raise TypeError(f"cannot pass a value of kind {{kind}}")
    keep.append(buf)
    return ctypes.addressof(buf)


def _from_slot(desc, slot, taken=None):
    """Read a Python value out of a slot."""
    kind = desc[0]
    if kind in _INT_RANGES:
        return slot.i
    if kind == "char":
        return _chr(slot.i)
    if kind == "bool":
        return slot.i != 0
    if kind == "float":
        return slot.d
    if kind == "unit":
        return None
    return _from_ptr(desc, slot.p, taken)


def _from_ptr(desc, address, taken=None):
    """Copy the value at a C address into Python objects.

    Handles found on the way become Python objects, which then own them; each
    one is also added to the list taken, if given.
    """
    kind = desc[0]
    if kind == "handle":
        handle = desc[1]._wrap(address)
        if taken is not None:
            taken.append(handle)
        return handle
    if kind == "option":
        if not address:
            return None
        return _from_slot(desc[1], _Slot.from_address(address), taken)
    if not address:
        raise ValueError(f"unexpected NULL for a value of kind {{kind}}")
    if kind == "string":
        # An OCaml string is any sequence of bytes. Bytes that are not valid
        # UTF-8 become lone surrogates, which encode back to the same bytes.
        length = ctypes.c_int64.from_address(address).value
        return ctypes.string_at(address + 8, length).decode("utf-8", "surrogateescape")
    if kind == "bytes":
        length = ctypes.c_int64.from_address(address).value
        return ctypes.string_at(address + 8, length)
    if kind == "list":
        length = ctypes.c_int64.from_address(address).value
        items = (_Slot * length).from_address(address + _SLOT_SIZE)
        return [_from_slot(desc[1], items[index], taken) for index in _range(length)]
    if kind == "tuple":
        items = (_Slot * (_len(desc) - 1)).from_address(address)
        return _tuple(
            _from_slot(desc[index + 1], items[index], taken) for index in _range(_len(desc) - 1)
        )
    raise TypeError(f"cannot read a value of kind {{kind}}")


def _from_result(desc, address):
    """Like _from_ptr, for a result that contains handles.

    If the conversion fails part of the way, the handles that no Python object
    owns yet are released, since freeing the result does not release them.
    """
    taken = []
    try:
        return _from_ptr(desc, address, taken)
    except BaseException:
        _drop_handles(desc, address, {{handle._ptr for handle in taken}})
        raise


def _drop_handles(desc, address, owned):
    """Release the handles in the value at a C address, except those in owned."""
    kind = desc[0]
    if not address or kind in ("string", "bytes"):
        return
    if kind == "handle":
        if address not in owned:
            _lib.polyglot_release_handle(address)
        return
    if kind == "option":
        parts = [(desc[1], _Slot.from_address(address))]
    elif kind == "list":
        length = ctypes.c_int64.from_address(address).value
        items = (_Slot * length).from_address(address + _SLOT_SIZE)
        parts = [(desc[1], items[index]) for index in _range(length)]
    else:
        items = (_Slot * (_len(desc) - 1)).from_address(address)
        parts = [(desc[index + 1], items[index]) for index in _range(_len(desc) - 1)]
    for part, slot in parts:
        if part[0] in ("handle", "option", "list", "tuple"):
            _drop_handles(part, slot.p, owned)

# ------------------------------------------------------------------------------
'''


# Names a generated function must not take, because the generated module uses
# them itself: its imports, the types named in annotations, and every private
# name of the runtime above.
RESERVED_FUNCTION_NAMES = frozenset(
    {"ctypes", "struct", "sys", "threading", "int", "float", "bool", "str", "bytes"}
    | {"_lib", "_lib_ext", "_lib_names", "_lib_path"}
    | set(re.findall(r"\b_[A-Za-z]\w*", RUNTIME))
)


class PythonGenerator:
    """Generate Python wrapper code."""

    # Map IR types to Python type hints
    PY_TYPE_MAP: dict[str, str] = {
        "string": "str",
        "int": "int",
        "float": "float",
        "bool": "bool",
        "unit": "None",
        "int32": "int",
        "int64": "int",
        "nativeint": "int",
        "char": "str",
        "bytes": "bytes",
    }

    # Map IR types to the ctypes used at the top level of a call
    CTYPES_MAP: dict[str, str] = {
        **{name: scalar.ctypes for name, scalar in marshal.SCALAR_TYPES.items()},
        **{name: "ctypes.c_void_p" for name in marshal.BUFFERS},
    }

    @staticmethod
    def _docstring(text: str, indent: str) -> list[str]:
        """
        Lines of a docstring holding the given text.

        The text comes from the source file, so anything that would end the
        string early or be read as an escape sequence is escaped.
        """
        text = text.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
        if text.endswith('"'):
            text = text[:-1] + '\\"'
        lines = text.split("\n")
        if len(lines) == 1:
            return [f'{indent}"""{lines[0]}"""']
        body = [f"{indent}{line}" if line else "" for line in lines[1:]]
        return [f'{indent}"""{lines[0]}', *body, f'{indent}"""']

    @staticmethod
    def error_class_name(module_name: str) -> str:
        """
        Name of the exception class of a generated module: "<Module>Error".

        A module called "value" would get "ValueError", which would hide the
        builtin inside the generated module, so such a name gets a trailing
        underscore.
        """
        name = sanitize_module_name(module_name).capitalize() + "Error"
        return name + "_" if hasattr(builtins, name) else name

    @staticmethod
    def python_names(module: IRModule) -> dict[str, str]:
        """
        Map each OCaml function name to the name of its Python wrapper.

        The names are the same unless the OCaml name cannot be used in the
        generated module: a Python keyword ("lambda"), or a name the module
        itself relies on ("sys", "int", "_lib"). Those get a trailing
        underscore, following PEP 8 ("lambda_").
        """
        names: dict[str, str] = {}
        taken = set(RESERVED_FUNCTION_NAMES) | {f.name for f in module.functions}
        for func in module.functions:
            name = func.name
            if keyword.iskeyword(name) or name in RESERVED_FUNCTION_NAMES:
                name += "_"
                while name in taken:
                    name += "_"
                taken.add(name)
            names[func.name] = name
        return names

    @staticmethod
    def _sanitize_identifier(name: str) -> str:
        """Sanitize a name to be a valid Python identifier."""
        # Replace hyphens and other non-identifier chars with underscores
        sanitized = name.replace("-", "_").replace(".", "_")
        # Ensure it starts with a letter or underscore
        if sanitized and not (sanitized[0].isalpha() or sanitized[0] == "_"):
            sanitized = "_" + sanitized
        return sanitized

    def generate(self, module: IRModule, module_name: str) -> str:
        """Generate Python wrapper module."""
        marshal.check_module(module)
        # Sanitize module name for Python identifiers and filenames
        safe_name = sanitize_module_name(module_name)
        error_class = self.error_class_name(module_name)
        names = self.python_names(module)

        lines = [
            "# Generated by polyglot-ffi",
            f"# {safe_name}_py.py",
            *(self._docstring(module.doc, "") if module.doc else []),
            "",
            "import atexit",
            "import ctypes",
            "import struct",
            "import sys",
            "import threading",
            "from pathlib import Path",
            "from typing import Optional, List, Tuple, Any",
            "",
            "# The shared library is built next to this file by `dune build`. Its",
            "# extension is the one OCaml uses for shared libraries on the platform.",
            "if sys.platform == 'darwin':",
            "    _lib_ext = ('so', 'dylib')",
            "elif sys.platform == 'win32':",
            "    _lib_ext = ('dll',)",
            "else:",
            "    _lib_ext = ('so',)",
            "",
            "# Load the shared library",
            f'_lib_names = [f"lib{safe_name}.{{ext}}" for ext in _lib_ext]',
            "_lib_path = next(",
            "    (Path(__file__).parent / name for name in _lib_names"
            " if (Path(__file__).parent / name).exists()),",
            "    Path(__file__).parent / _lib_names[0],",
            ")",
            "try:",
            "    _lib = ctypes.CDLL(str(_lib_path))",
            "except OSError as _error:",
            "    raise ImportError(",
            f'        f"{safe_name}_py cannot load the OCaml library {{_lib_path.name}}"',
            '        + (f": {_error}" if _lib_path.exists() else ", which has not been built")',
            '        + f". Build it by running `dune build` in {_lib_path.parent.resolve()}."',
            "    ) from _error",
            "",
            "# Initialize OCaml runtime",
            "_lib.polyglot_init.argtypes = []",
            "_lib.polyglot_init.restype = None",
            "_lib.polyglot_init()",
            "_lib.polyglot_flush.argtypes = []",
            "_lib.polyglot_flush.restype = None",
            "# Flush what OCaml printed, and run its at_exit functions, when Python exits",
            "atexit.register(_lib.polyglot_flush)",
            "",
            "# Error reporting and handle release",
            "_lib.polyglot_take_error.argtypes = []",
            "_lib.polyglot_take_error.restype = ctypes.c_void_p",
            "_lib.polyglot_free_error.argtypes = [ctypes.c_void_p]",
            "_lib.polyglot_free_error.restype = None",
            "_lib.polyglot_release_handle.argtypes = [ctypes.c_void_p]",
            "_lib.polyglot_release_handle.restype = None",
            "",
            f"class {error_class}(Exception):",
            f'    """Raised when {module_name} operations fail"""',
            "    pass",
            "",
        ]
        lines.extend(RUNTIME.strip("\n").split("\n"))
        lines.extend(
            [
                "",
                "",
                "# An exception raised while the OCaml module was starting",
                "try:",
                "    _check_error()",
                "except RuntimeError as _error:",
                "    raise ImportError(",
                f'        f"{safe_name}_py: the OCaml code failed to start: {{_error}}"',
                "    ) from None",
            ]
        )
        lines.append("")

        # One class per named type, so that handles of different types cannot
        # be mixed up and the names used in the type hints exist
        for ir_type in marshal.handle_types(module):
            lines.append(f"class {marshal.handle_class(ir_type)}(_Handle):")
            summary = f"Handle to an OCaml value of type {ir_type.name}"
            type_doc = module.type_docs.get(ir_type.name, "")
            lines.extend(
                self._docstring(f"{type_doc}\n\n{summary}" if type_doc else summary, "    ")
            )
            lines.append("")
            lines.append("    __slots__ = ()")
            lines.append("")

        # Configure the functions that release returned values
        to_free = marshal.return_types_to_free(module)
        if to_free:
            lines.append("# Configure memory cleanup functions")
            for ir_type in to_free:
                name = f"polyglot_free_{marshal.mangle(ir_type)}"
                lines.append(f"_lib.{name}.argtypes = [ctypes.c_void_p]")
                lines.append(f"_lib.{name}.restype = None")
            lines.append("")

        # Configure ctypes for each function
        for func in module.functions:
            lines.append(f"# Configure {func.name}")
            # Unit parameters carry no data and do not appear in the C signature
            argtypes = [self._get_ctypes(p.type) for p in self._c_params(func)]
            lines.append(f"_lib.ml_{func.name}.argtypes = [{', '.join(argtypes)}]")
            lines.append(f"_lib.ml_{func.name}.restype = {self._get_ctypes(func.return_type)}")
            lines.append("")

        # Generate wrapper functions
        for func in module.functions:
            lines.extend(
                self._generate_function_wrapper(func, module_name, error_class, names[func.name])
            )
            lines.append("")

        return "\n".join(lines)

    @staticmethod
    def _c_params(func: IRFunction) -> list[IRParameter]:
        """Parameters that appear in the C signature (unit carries no data)."""
        return [p for p in func.params if not marshal.is_unit(p.type)]

    def _generate_function_wrapper(
        self, func: IRFunction, module_name: str, error_class: str, python_name: str | None = None
    ) -> list:
        """Generate Python wrapper for a single function."""
        lines = []
        python_name = python_name or func.name

        # Function signature (unit parameters are left out of the Python signature)
        c_params = self._c_params(func)
        params = [f"{p.name}: {self._get_py_type(p.type)}" for p in c_params]
        return_type = self._get_py_type(func.return_type)

        lines.append(f"def {python_name}({', '.join(params)}) -> {return_type}:")

        # Docstring: the documentation comment from the .mli, if there is one
        lines.extend(self._docstring(func.doc or f"Call OCaml {func.name} function", "    "))

        # Buffers built for the arguments, and handles passed in them, must stay
        # alive until the call returns
        if any(self._is_pointer(p.type) for p in c_params):
            lines.append("    keep: list = []")
        lines.append("    try:")

        call_args = [self._arg_expr(p) for p in c_params]
        lines.append(f"        result = _lib.ml_{func.name}({', '.join(call_args)})")
        lines.append("        _check_error()")

        ret = func.return_type
        if marshal.is_unit(ret):
            lines.append("        return None")
        elif ret.kind == TypeKind.PRIMITIVE and ret.name == "bool":
            lines.append("        return _bool(result)")
        elif ret.kind == TypeKind.PRIMITIVE and ret.name == "char":
            lines.append("        return _chr(result)")
        elif marshal.is_scalar(ret):
            lines.append("        return result")
        elif marshal.is_handle(ret):
            lines.append(f"        return _from_ptr({marshal.descriptor(ret)}, result)")
        else:
            # The C side allocated the result; copy it out, then release it
            convert = "_from_result" if self._has_handle(ret) else "_from_ptr"
            lines.append("        try:")
            lines.append(f"            return {convert}({marshal.descriptor(ret)}, result)")
            lines.append("        finally:")
            lines.append(f"            _lib.polyglot_free_{marshal.mangle(ret)}(result)")

        # Error handling
        lines.append("    except Exception as e:")
        lines.append(f'        raise {error_class}(f"{func.name} failed: {{e}}") from e')
        if any(self._has_handle(p.type) for p in c_params):
            lines.append("    finally:")
            lines.append("        _unpin(keep)")

        return lines

    @staticmethod
    def _has_handle(ir_type: IRType) -> bool:
        """True if a value of this type is, or contains, a handle."""
        return any(marshal.is_handle(t) for t in marshal.walk(ir_type))

    @staticmethod
    def _is_pointer(ir_type: IRType) -> bool:
        """True if a value of this type is passed as a pointer."""
        return not marshal.is_scalar(ir_type)

    def _arg_expr(self, param: IRParameter) -> str:
        """Python expression converting an argument for the C call."""
        ir_type = param.type
        if ir_type.kind == TypeKind.PRIMITIVE:
            if ir_type.name == "int":
                return f"_check_int({param.name})"
            if ir_type.name in marshal.INT_RANGES:
                return f'_check_int({param.name}, "{ir_type.name}")'
            if ir_type.name == "char":
                return f"_char_code({param.name})"
            if ir_type.name == "float":
                return f"_check_float({param.name})"
            if ir_type.name == "bool":
                return f"_check_bool({param.name})"
        return f"_to_ptr({marshal.descriptor(ir_type)}, {param.name}, keep)"

    def _get_py_type(self, ir_type: IRType) -> str:
        """
        Convert IR type to Python type hint.

        Handles:
        - Primitives: str, int, float, bool, None
        - Options: Optional[T]
        - Lists: List[T]
        - Tuples: Tuple[T1, T2, ...]
        - Custom types: Class names
        """
        if ir_type.is_primitive():
            return self.PY_TYPE_MAP[ir_type.name]

        # Handle option types
        if ir_type.kind == TypeKind.OPTION:
            if ir_type.params:
                inner_type = self._get_py_type(ir_type.params[0])
                return f"Optional[{inner_type}]"
            return "Optional[Any]"

        # Handle list types
        if ir_type.kind == TypeKind.LIST:
            if ir_type.params:
                inner_type = self._get_py_type(ir_type.params[0])
                return f"List[{inner_type}]"
            return "List[Any]"

        # Handle tuple types
        if ir_type.kind == TypeKind.TUPLE:
            if ir_type.params:
                tuple_types = [self._get_py_type(p) for p in ir_type.params]
                return f"Tuple[{', '.join(tuple_types)}]"
            return "Tuple[Any, ...]"

        # Handle custom types (records, variants)
        if ir_type.kind in (TypeKind.CUSTOM, TypeKind.RECORD, TypeKind.VARIANT):
            # Use the type name as a class name (with capitalization)
            return marshal.handle_class(ir_type)

        raise ValueError(f"Unsupported type for Python generation: {ir_type}")

    def _get_ctypes(self, ir_type: IRType) -> str:
        """
        Convert IR type to the ctypes type used at the top level of a call.

        int, float and bool are native; everything else is a pointer to a value
        laid out as described in the generated C header.
        """
        reason = marshal.unsupported_reason(ir_type)
        if reason:
            raise ValueError(f"Unsupported type for ctypes: '{ir_type.name}' uses {reason}")
        if ir_type.kind == TypeKind.PRIMITIVE:
            return self.CTYPES_MAP[ir_type.name]
        return "ctypes.c_void_p"
