"""
Naming utilities for sanitizing identifiers across different systems.
"""

import keyword


def sanitize_for_dune(name: str) -> str:
    """
    Sanitize a name to be valid for Dune build system.

    Dune library names must only contain: A-Z, a-z, 0-9, _

    Args:
        name: Original name (may contain hyphens, etc.)

    Returns:
        Sanitized name with hyphens replaced by underscores

    Example:
        >>> sanitize_for_dune("my-crypto-lib")
        'my_crypto_lib'
    """
    return name.replace("-", "_")


def sanitize_for_python(name: str) -> str:
    """
    Sanitize a name to be valid for Python identifiers.

    Python identifiers must start with letter or underscore,
    and contain only letters, digits, and underscores.

    Args:
        name: Original name (may contain hyphens, etc.)

    Returns:
        Sanitized name valid for Python

    Example:
        >>> sanitize_for_python("my-crypto-lib")
        'my_crypto_lib'
    """
    return name.replace("-", "_")


def sanitize_for_c(name: str) -> str:
    """
    Sanitize a name to be valid for C identifiers.

    C identifiers must start with letter or underscore,
    and contain only letters, digits, and underscores.

    Args:
        name: Original name (may contain hyphens, etc.)

    Returns:
        Sanitized name valid for C

    Example:
        >>> sanitize_for_c("my-crypto-lib")
        'my_crypto_lib'
    """
    return name.replace("-", "_")


# Names a parameter of a generated function must not have: keywords of the
# target languages, and names the generated C and Python code use themselves.
_C_KEYWORDS = frozenset("""
    auto break case char const continue default do double else enum extern
    float for goto if inline int long register restrict return short signed
    sizeof static struct switch typedef union unsigned void volatile while
    asm typeof alignof bool true false value result closure ml_args ml_result
    local_roots
    intnat uintnat malloc free memcpy strdup fputs abort stderr errno
""".split())
# Namespaces of the generated C code, the OCaml runtime and the C library
_C_PREFIXES = ("pg_", "ml_", "caml_", "polyglot_", "pthread_")
_PYTHON_RESERVED = frozenset(keyword.kwlist) | {"keep", "result", "e"}


def safe_parameter_name(name: str) -> str:
    """
    Turn an OCaml label into a parameter name valid in C and Python.

    A prime becomes "_prime", and a name that is a keyword in either language,
    or that the generated code may use itself (including anything starting
    with "pg_" or "caml_", or ending in "_t"), gets a trailing underscore. A
    leading underscore is dropped, so the name cannot clash with the private
    names of the generated Python module.

    Example:
        >>> safe_parameter_name("from")
        'from_'
        >>> safe_parameter_name("x'")
        'x_prime'
    """
    name = name.replace("'", "_prime").lstrip("_") or "arg"
    reserved_in_c = (
        name in _C_KEYWORDS
        or name.startswith(_C_PREFIXES)
        or name.endswith("_t")  # typedef names: int64_t, size_t, mlsize_t
    )
    if reserved_in_c or name in _PYTHON_RESERVED:
        name += "_"
    return name


_RESERVED_MODULE_NAMES = frozenset(
    {"c", "ctypes", "type_description", "function_description", "types_generated"}
)


def sanitize_module_name(name: str) -> str:
    """
    Sanitize a module name for use across all systems.

    This is the main function to use for module names that need to work
    in Dune, Python, C, and OCaml.

    OCaml module names must:
    - Start with a letter (not a digit or underscore)
    - Contain only letters, digits, and underscores

    Args:
        name: Original module name

    Returns:
        Sanitized module name safe for all systems

    Raises:
        ValueError: If the name cannot be sanitized to a valid module name

    Example:
        >>> sanitize_module_name("my-crypto-lib")
        'my_crypto_lib'
        >>> sanitize_module_name("123invalid")
        ValueError: Module name '123invalid' is invalid...
    """
    # Replace hyphens with underscores
    sanitized = name.replace("-", "_")

    # Check if it starts with a digit
    if sanitized and sanitized[0].isdigit():
        raise ValueError(
            f"Module name '{name}' is invalid: OCaml module names cannot start with a digit.\n"
            f"  Suggestions:\n"
            f"  • Rename the file to start with a letter (e.g., 'module_{name}')\n"
            f"  • Use a descriptive prefix (e.g., 'lib_{name}' or 'test_{name}')"
        )

    # Check if it starts with an underscore (also invalid in OCaml modules)
    if sanitized and sanitized[0] == "_":
        raise ValueError(
            f"Module name '{name}' is invalid: OCaml module names cannot start with an underscore.\n"  # noqa: E501
            f"  Suggestions:\n"
            f"  • Rename the file to start with a letter (e.g., 'module{name}')\n"
            f"  • Remove leading underscores"
        )

    # Check for characters that cannot be in a module name (spaces, dots, slashes...)
    invalid = sorted(
        {char for char in sanitized if not (char.isascii() and (char.isalnum() or char == "_"))}
    )
    if invalid and sanitized.replace("_", "").strip():
        shown = ", ".join(repr(char) for char in invalid)
        raise ValueError(
            f"Module name '{name}' is invalid: it contains {shown}.\n"
            f"  Suggestions:\n"
            f"  • Use only ASCII letters, digits, hyphens and underscores (e.g., 'my_lib')"
        )

    # Check if it's empty or contains only invalid characters
    if not sanitized or not sanitized.replace("_", "").isalnum():
        raise ValueError(
            f"Module name '{name}' is invalid: must contain at least one letter or digit.\n"
            f"  Suggestions:\n"
            f"  • Use a descriptive name with letters (e.g., 'mymodule')"
        )

    # Modules the generated dune library contains itself
    if sanitized.lower() in _RESERVED_MODULE_NAMES:
        raise ValueError(
            f"Module name '{name}' is invalid: the generated bindings contain a module "
            f"of that name.\n"
            f"  Suggestions:\n"
            f"  • Choose another name (e.g., '{sanitized}_lib')"
        )

    return sanitized
