"""
Intermediate Representation (IR) type definitions.

This module defines language-agnostic types that serve as a bridge
between source language parsers and target language generators.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class TypeKind(Enum):
    """Categories of types in the IR."""

    PRIMITIVE = "primitive"
    OPTION = "option"
    LIST = "list"
    TUPLE = "tuple"
    RECORD = "record"
    VARIANT = "variant"
    FUNCTION = "function"
    CUSTOM = "custom"


@dataclass
class IRType:
    """
    Language-agnostic type representation.

    Examples:
        - Primitive: IRType(kind=PRIMITIVE, name="string")
        - Option: IRType(kind=OPTION, name="option", params=[IRType(...)])
        - List: IRType(kind=LIST, name="list", params=[IRType(...)])
        - Record: IRType(kind=RECORD, name="user", fields={"name": IRType(...), ...})
    """

    kind: TypeKind
    name: str
    params: list["IRType"] = field(default_factory=list)
    fields: dict[str, "IRType"] = field(default_factory=dict)
    variants: dict[str, Optional["IRType"]] = field(default_factory=dict)

    def __str__(self) -> str:
        """String representation for debugging."""
        if self.kind == TypeKind.PRIMITIVE:
            return self.name
        elif self.kind == TypeKind.OPTION:
            return f"{self.params[0]} option"
        elif self.kind == TypeKind.LIST:
            return f"{self.params[0]} list"
        elif self.kind == TypeKind.TUPLE:
            types = " * ".join(str(p) for p in self.params)
            return f"({types})"
        elif self.kind == TypeKind.RECORD:
            return f"record {self.name}"
        elif self.kind == TypeKind.VARIANT:
            return f"variant {self.name}"
        return self.name

    def is_primitive(self) -> bool:
        """Check if this is a primitive type."""
        return self.kind == TypeKind.PRIMITIVE

    def is_container(self) -> bool:
        """Check if this is a container type (option, list, etc.)."""
        return self.kind in (TypeKind.OPTION, TypeKind.LIST, TypeKind.TUPLE)

    def is_composite(self) -> bool:
        """Check if this is a composite type (record, variant)."""
        return self.kind in (TypeKind.RECORD, TypeKind.VARIANT)


@dataclass
class IRParameter:
    """Function parameter representation."""

    name: str
    type: IRType

    def __str__(self) -> str:
        return f"{self.name}: {self.type}"


@dataclass
class IRFunction:
    """
    Language-agnostic function representation.

    Attributes:
        name: Function name
        params: List of parameters
        return_type: Return type
        doc: Documentation string
        is_async: Whether function is async/concurrent
        ocaml_name: The name in the OCaml source, when it is not a valid
            identifier in the target languages (f' is bound as f_prime).
            Defaults to name.
    """

    name: str
    params: list[IRParameter]
    return_type: IRType
    doc: str = ""
    is_async: bool = False
    ocaml_name: str = ""

    def __post_init__(self) -> None:
        if not self.ocaml_name:
            self.ocaml_name = self.name

    def __str__(self) -> str:
        params_str = ", ".join(str(p) for p in self.params)
        return f"{self.name}({params_str}) -> {self.return_type}"

    @property
    def arity(self) -> int:
        """Number of parameters."""
        return len(self.params)


@dataclass
class IRTypeDefinition:
    """
    Custom type definition (record or variant).

    Examples:
        Record:
            IRTypeDefinition(
                name="user",
                kind=RECORD,
                fields={"name": IRType(...), "age": IRType(...)}
            )

        Variant:
            IRTypeDefinition(
                name="result",
                kind=VARIANT,
                variants={"Ok": IRType(...), "Error": IRType(...)}
            )
    """

    name: str
    kind: TypeKind
    fields: dict[str, IRType] = field(default_factory=dict)
    variants: dict[str, IRType | None] = field(default_factory=dict)
    doc: str = ""

    def __str__(self) -> str:
        if self.kind == TypeKind.RECORD:
            fields_str = ", ".join(f"{k}: {v}" for k, v in self.fields.items())
            return f"type {self.name} = {{ {fields_str} }}"
        elif self.kind == TypeKind.VARIANT:
            variants_str = " | ".join(
                f"{k}" + (f" of {v}" if v else "") for k, v in self.variants.items()
            )
            return f"type {self.name} = {variants_str}"
        return f"type {self.name}"


@dataclass
class IRModule:
    """
    Top-level module representation.

    Contains all functions and type definitions from a source file.
    """

    name: str
    functions: list[IRFunction] = field(default_factory=list)
    type_definitions: list[IRTypeDefinition] = field(default_factory=list)
    doc: str = ""
    # Declarations the parser recognised but skipped, each as "line N: reason"
    warnings: list[str] = field(default_factory=list)
    # Documentation of the types the file declares, by type name. It includes
    # abstract types and aliases, which have no entry in type_definitions.
    type_docs: dict[str, str] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"Module {self.name} ({len(self.functions)} functions, {len(self.type_definitions)} types)"  # noqa: E501

    def get_function(self, name: str) -> IRFunction | None:
        """Get function by name."""
        for func in self.functions:
            if func.name == name:
                return func
        return None

    def get_type(self, name: str) -> IRTypeDefinition | None:
        """Get type definition by name."""
        for typedef in self.type_definitions:
            if typedef.name == name:
                return typedef
        return None


# Helper functions for creating common IR types


def ir_primitive(name: str) -> IRType:
    """Create a primitive type."""
    return IRType(kind=TypeKind.PRIMITIVE, name=name)


def ir_option(inner: IRType) -> IRType:
    """Create an option type."""
    return IRType(kind=TypeKind.OPTION, name="option", params=[inner])


def ir_list(inner: IRType) -> IRType:
    """Create a list type."""
    return IRType(kind=TypeKind.LIST, name="list", params=[inner])


def ir_tuple(*types: IRType) -> IRType:
    """Create a tuple type."""
    return IRType(kind=TypeKind.TUPLE, name="tuple", params=list(types))


# Common primitive types
STRING = ir_primitive("string")
INT = ir_primitive("int")
FLOAT = ir_primitive("float")
BOOL = ir_primitive("bool")
UNIT = ir_primitive("unit")
INT32 = ir_primitive("int32")
INT64 = ir_primitive("int64")
NATIVEINT = ir_primitive("nativeint")
CHAR = ir_primitive("char")
BYTES = ir_primitive("bytes")
