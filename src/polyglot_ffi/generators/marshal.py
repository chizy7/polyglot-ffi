"""
Shared marshaling model for the C stub and Python generators.

Every OCaml value crosses the C boundary in one layout, defined recursively,
so any nesting of option, list and tuple is handled by the same code:

- A *slot* is 8 bytes: ``union { int64_t i; double d; void* p; }``.
- ``int``, ``bool`` and ``unit`` use ``i``; ``float`` uses ``d``; everything
  else uses ``p``.
- ``string``  -> ``p`` points to ``{ int64_t len; char data[len + 1]; }``.
- ``'a option`` -> ``p`` is NULL for ``None``, else points to one slot.
- ``'a list``  -> ``p`` points to ``{ int64_t len; ml_slot items[len]; }``.
- tuple        -> ``p`` points to an array with one slot per element.
- named types -> ``p`` is a handle: a pointer to a box, registered as a GC
  root, that holds the OCaml value.

At the top level of a function, ``int``, ``float`` and ``bool`` are passed as
native C values and everything else as the pointer a slot would hold.

Values passed in are owned by the caller. Values returned are allocated with
``malloc`` and released with the ``polyglot_free_<type>`` function generated
for the return type. Handles are the exception: each one is released on its
own with ``polyglot_release_handle``, so freeing a result leaves the handles
inside it alive.
"""

import builtins
import keyword

from polyglot_ffi.ir.types import IRFunction, IRModule, IRType, TypeKind
from polyglot_ffi.utils.errors import GenerationError

SCALARS = ("int", "float", "bool", "unit")
PRIMITIVES = SCALARS + ("string",)

# OCaml's int is 63 bits wide on 64-bit platforms.
OCAML_INT_MIN = -(2**62)
OCAML_INT_MAX = 2**62 - 1

_HANDLE_KINDS = (TypeKind.CUSTOM, TypeKind.RECORD, TypeKind.VARIANT)


def is_unit(ir_type: IRType) -> bool:
    """True for the OCaml unit type."""
    return ir_type.kind == TypeKind.PRIMITIVE and ir_type.name == "unit"


def is_scalar(ir_type: IRType) -> bool:
    """True for types that fit in a slot without a pointer."""
    return ir_type.kind == TypeKind.PRIMITIVE and ir_type.name in SCALARS


def is_handle(ir_type: IRType) -> bool:
    """True for named types, which are passed as opaque handles."""
    return ir_type.kind in _HANDLE_KINDS


def unsupported_reason(ir_type: IRType) -> str | None:
    """Explain why a type cannot be marshaled, or return None if it can."""
    if ir_type.kind == TypeKind.PRIMITIVE:
        if ir_type.name in PRIMITIVES:
            return None
        if ir_type.name.startswith("'"):
            return f"type variable {ir_type.name} (polymorphic functions are not supported)"
        return f"unknown primitive type '{ir_type.name}'"
    if is_handle(ir_type):
        return None
    if ir_type.kind == TypeKind.OPTION or ir_type.kind == TypeKind.LIST:
        if not ir_type.params or len(ir_type.params) != 1:
            return f"'{ir_type.name}' without an element type"
        return unsupported_reason(ir_type.params[0])
    if ir_type.kind == TypeKind.TUPLE:
        if not ir_type.params or len(ir_type.params) < 2:
            return "a tuple with fewer than two elements"
        for param in ir_type.params:
            reason = unsupported_reason(param)
            if reason:
                return reason
        return None
    if ir_type.kind == TypeKind.FUNCTION:
        return "function types (callbacks are not supported)"
    return f"type kind '{ir_type.kind.value}'"


def check_function(func: IRFunction) -> None:
    """Raise GenerationError if any type in the signature cannot be marshaled."""
    positions = [(f"parameter {i + 1}", p.type) for i, p in enumerate(func.params)]
    positions.append(("the return type", func.return_type))
    for where, ir_type in positions:
        reason = unsupported_reason(ir_type)
        if reason:
            raise GenerationError(
                f"Cannot generate bindings for '{func.name}': {where} uses {reason}",
                suggestions=[
                    "Supported types: int, float, bool, string, unit, named types, "
                    "and any nesting of option, list and tuple over them",
                    "Remove the declaration from the .mli, or wrap the value in a named type",
                ],
            )


def check_module(module: IRModule) -> None:
    """Raise GenerationError for the first function that cannot be marshaled."""
    for func in module.functions:
        check_function(func)


def mangle(ir_type: IRType) -> str:
    """Return a C identifier fragment that is unique for the structure of a type."""
    if ir_type.kind == TypeKind.PRIMITIVE:
        return ir_type.name
    if is_handle(ir_type):
        return "handle"
    if ir_type.kind == TypeKind.OPTION:
        return f"opt_{mangle(ir_type.params[0])}"
    if ir_type.kind == TypeKind.LIST:
        return f"list_{mangle(ir_type.params[0])}"
    if ir_type.kind == TypeKind.TUPLE:
        inner = "_".join(mangle(p) for p in ir_type.params)
        return f"tup{len(ir_type.params)}_{inner}"
    raise GenerationError(f"Cannot marshal type: {ir_type}")


# Names a handle class must not take: it would replace something the generated
# module, or code that uses it, relies on.
_RESERVED_CLASS_NAMES = frozenset(dir(builtins)) | {"Optional", "List", "Tuple", "Any", "Path"}


def handle_class(ir_type: IRType) -> str:
    """
    Name of the Python class that wraps handles of a named type.

    The type name is capitalized ("user" -> "User"). A trailing underscore is
    added when that would be a Python keyword or hide a name the generated
    module uses ("none" -> "None_", "optional" -> "Optional_"), and a name
    that does not start with a letter is prefixed ("_state" -> "T_state") so
    that it cannot clash with the module's private names.
    """
    name = ir_type.name.capitalize()
    if not name[:1].isalpha():
        name = "T" + name
    if keyword.iskeyword(name) or name in _RESERVED_CLASS_NAMES:
        name += "_"
    return name


def handle_types(module: IRModule) -> list[IRType]:
    """Distinct named types used in a module's signatures, in order of first use."""
    seen: dict[str, IRType] = {}
    for func in module.functions:
        for ir_type in [p.type for p in func.params] + [func.return_type]:
            for component in walk(ir_type):
                if is_handle(component):
                    seen.setdefault(component.name, component)
    return list(seen.values())


def needs_free(ir_type: IRType) -> bool:
    """True if a returned value of this type owns malloc'd memory."""
    return not is_scalar(ir_type) and not is_handle(ir_type)


def descriptor(ir_type: IRType) -> str:
    """Return the Python literal the generated runtime uses to describe a type."""
    if ir_type.kind == TypeKind.PRIMITIVE:
        return f'("{ir_type.name}",)'
    if is_handle(ir_type):
        return f'("handle", {handle_class(ir_type)})'
    if ir_type.kind == TypeKind.OPTION:
        return f'("option", {descriptor(ir_type.params[0])})'
    if ir_type.kind == TypeKind.LIST:
        return f'("list", {descriptor(ir_type.params[0])})'
    if ir_type.kind == TypeKind.TUPLE:
        inner = ", ".join(descriptor(p) for p in ir_type.params)
        return f'("tuple", {inner})'
    raise GenerationError(f"Cannot marshal type: {ir_type}")


def walk(ir_type: IRType) -> list[IRType]:
    """Return a type's components, innermost first, ending with the type itself."""
    result: list[IRType] = []
    if ir_type.kind in (TypeKind.OPTION, TypeKind.LIST, TypeKind.TUPLE):
        for param in ir_type.params:
            result.extend(walk(param))
    result.append(ir_type)
    return result


def return_types_to_free(module: IRModule) -> list[IRType]:
    """Distinct return types that need an exported free function."""
    seen: dict[str, IRType] = {}
    for func in module.functions:
        if needs_free(func.return_type):
            seen.setdefault(mangle(func.return_type), func.return_type)
    return list(seen.values())
