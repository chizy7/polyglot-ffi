"""
OCaml .mli parser for extracting function signatures and types.

The parser works in three steps:

1. Comments, attributes and string literals are blanked out, so that nothing
   inside them can be mistaken for a declaration. Positions are preserved.
2. The file is cut into items. An item starts at a keyword such as ``val`` or
   ``type`` and runs to the next one, wherever the line breaks fall.
3. Each ``val``, ``external`` and ``type`` item at the top level is parsed.
   Constructs that are recognised but cannot be bound (nested modules,
   classes, operators, constants) are skipped with a warning.
"""

import re
import textwrap
from dataclasses import dataclass
from pathlib import Path

from polyglot_ffi.ir.types import (
    BOOL,
    BYTES,
    CHAR,
    FLOAT,
    INT,
    INT32,
    INT64,
    NATIVEINT,
    STRING,
    UNIT,
    IRFunction,
    IRModule,
    IRParameter,
    IRType,
    IRTypeDefinition,
    TypeKind,
    ir_list,
    ir_option,
    ir_primitive,
    ir_tuple,
)
from polyglot_ffi.utils.errors import (
    ParseError,
    suggest_type_fix,
)
from polyglot_ffi.utils.naming import safe_parameter_name


def _split_type(text: str, separator: str, line_num: int) -> list[str]:
    """Split only at operators outside parentheses, preserving nested type expressions."""
    parts = []
    start = depth = 0
    for match in re.finditer(r"\(|\)|->|\*", text):
        token = match.group()
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
            if depth < 0:
                raise ParseError("Unbalanced parentheses in type", line=line_num)
        elif depth == 0 and token == separator:
            parts.append(text[start : match.start()].strip())
            start = match.end()
    if depth:
        raise ParseError("Unbalanced parentheses in type", line=line_num)
    parts.append(text[start:].strip())
    return parts


def _split_top_level(text: str, separator: str) -> list[str]:
    """Split at a one-character separator outside (), {}, [] and <>."""
    parts = []
    start = depth = 0
    for index, char in enumerate(text):
        if char in "({[":
            depth += 1
        elif char in ")}]":
            depth -= 1
        elif char == separator and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    parts.append(text[start:].strip())
    return parts


def _strip_enclosing_parens(text: str) -> str:
    """Remove parentheses that wrap the whole expression: "((a * b))" -> "a * b".

    "(a) * (b)" is returned unchanged, because its first parenthesis closes early.
    """
    text = text.strip()
    while text.startswith("(") and text.endswith(")"):
        depth = 0
        for index, char in enumerate(text):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    break
        if depth != 0 or index != len(text) - 1:
            break
        text = text[1:-1].strip()
    return text


def _blank(text: str, start: int, end: int, keep: int = 0) -> str:
    """The text of [start, end) as spaces, keeping newlines and `keep` characters at each end."""
    inner = text[start + keep : end - keep]
    blanked = "".join("\n" if char == "\n" else " " for char in inner)
    return text[start : start + keep] + blanked + text[end - keep : end]


def _string_end(text: str, start: int) -> int:
    """Index just past the string literal that starts at `start` (a double quote)."""
    index = start + 1
    while index < len(text):
        if text[index] == "\\":
            index += 2
        elif text[index] == '"':
            return index + 1
        else:
            index += 1
    return len(text)


# A character literal: 'a', '"', '\n', '\'', '\065', '\x41', '\o101'
CHAR_LITERAL_PATTERN = re.compile(
    r"'(?:\\(?:[\\'\"ntbr ]|[0-9]{3}|x[0-9a-fA-F]{2}|o[0-7]{3})|[^\\'\n])'"
)
# The start of a quoted string: {| or {id|
QUOTED_STRING_PATTERN = re.compile(r"\{([a-z_]*)\|")


def _literal_end(text: str, index: int) -> int | None:
    """
    Index just past the string or character literal at `index`, or None if
    there is none.

    OCaml reads literals even inside comments, so a comment marker or a
    bracket within one does not count.
    """
    if text[index] == '"':
        return _string_end(text, index)
    if text[index] == "'":
        char_literal = CHAR_LITERAL_PATTERN.match(text, index)
        return char_literal.end() if char_literal else None
    if text[index] == "{":
        quoted = QUOTED_STRING_PATTERN.match(text, index)
        if quoted:
            close = text.find(f"|{quoted.group(1)}}}", quoted.end())
            return len(text) if close < 0 else close + len(quoted.group(1)) + 2
    return None


def _comment_end(text: str, start: int) -> int | None:
    """Index just past the comment that starts at `start`, or None if it never ends.

    Comments nest, and a string literal inside a comment may contain "*)".
    """
    depth = 0
    index = start
    while index < len(text):
        if text.startswith("(*", index):
            depth += 1
            index += 2
        elif text.startswith("*)", index):
            depth -= 1
            index += 2
            if depth == 0:
                return index
        else:
            index = _literal_end(text, index) or index + 1
    return None


def _bracket_end(text: str, start: int) -> int:
    """Index just past the bracket group (attribute or extension) that starts at `start`.

    Brackets inside a comment or a literal are not part of the nesting.
    """
    depth = 0
    index = start
    while index < len(text):
        if text.startswith("(*", index):
            index = _comment_end(text, index) or len(text)
            continue
        literal_end = _literal_end(text, index)
        if literal_end is not None:
            index = literal_end
            continue
        if text[index] == "[":
            depth += 1
        elif text[index] == "]":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    return len(text)


def scan(content: str) -> tuple[str, list[tuple[int, int, str]]]:
    """
    Separate declarations from everything else.

    Returns the content with comments, attributes such as ``[@@deprecated]``,
    the contents of string literals and the ``;;`` separator replaced by
    spaces, and the documentation comments found on the way as
    (start, end, text). Newlines are kept, so every remaining character is at
    its original line and column.
    """
    out = []
    docs: list[tuple[int, int, str]] = []
    index = 0
    while index < len(content):
        if content.startswith("(*", index):
            end = _comment_end(content, index)
            if end is None:
                line = content.count("\n", 0, index) + 1
                raise ParseError("Comment is never closed", line=line)
            # (** ... *) documents a declaration; (**) and (*** ... *) do not
            if content.startswith("(**", index) and content[index + 3 : index + 4] not in (
                "*",
                ")",
            ):
                text = _clean_doc(content[index + 3 : end - 2])
                if text:
                    docs.append((index, end, text))
            out.append(_blank(content, index, end))
        elif content[index] == '"':
            end = _string_end(content, index)
            out.append(_blank(content, index, end, keep=1))
        elif content[index] == "{" and QUOTED_STRING_PATTERN.match(content, index):
            end = _literal_end(content, index) or len(content)
            out.append('"' + _blank(content, index + 1, end - 1) + '"')
        elif content.startswith(";;", index):
            end = index + 2
            out.append("  ")
        elif content.startswith("[@", index) or content.startswith("[%", index):
            end = _bracket_end(content, index)
            out.append(_blank(content, index, end))
        else:
            out.append(content[index])
            end = index + 1
        index = end
    return "".join(out), docs


def strip_comments(content: str) -> str:
    """Blank out everything that is not part of a declaration (see scan)."""
    return scan(content)[0]


def _clean_doc(text: str) -> str:
    """The text of a documentation comment, without the layout of the source file."""
    lines = text.strip().split("\n")
    rest = textwrap.dedent("\n".join(lines[1:])).split("\n") if len(lines) > 1 else []
    return "\n".join(line.rstrip() for line in [lines[0], *rest]).strip()


@dataclass
class _Item:
    """One declaration: its keyword, the text after it, and where it is."""

    kind: str  # the keyword; "and" is replaced by the kind it continues
    text: str
    line: int
    start: int  # offset of the keyword
    end: int  # offset just past the last character of the declaration
    depth: int  # 0 at the top level, more inside a nested signature
    doc: str = ""


def _ends_with_constructor(item: _Item | None) -> bool:
    """True for a variant type, whose last line ends with a constructor."""
    if item is None or item.kind != "type":
        return False
    body = item.text.rstrip()
    return "|" in body and not body.endswith("}")


# Deeper nesting than this is reported as a ParseError instead of a RecursionError.
MAX_TYPE_NESTING = 50

# A lowercase identifier, possibly with primes: x, f', my_value
LOWER_NAME = r"[a-z_][\w']*"
# A type constructor, possibly qualified: user, Hashtbl.t, Foo.Bar.t
TYPE_PATH = rf"(?:[A-Z][\w']*\.)*{LOWER_NAME}"


class OCamlParser:
    """
    Parse OCaml .mli interface files into IR.

    Supports:
    - Primitive types (string, bytes, char, int, int32, int64, nativeint, float, bool, unit)
    - Complex types (option, list, tuple, record, variant)
    - Type aliases, abstract types, and opaque types such as ``int array``
    - Labelled and optional arguments
    - Type variables ('a, 'b, etc.), which the generators reject
    """

    # Primitive type mappings
    PRIMITIVE_TYPES = {
        "string": STRING,
        "int": INT,
        "float": FLOAT,
        "bool": BOOL,
        "unit": UNIT,
        "int32": INT32,
        "int64": INT64,
        "nativeint": NATIVEINT,
        "char": CHAR,
        "bytes": BYTES,
    }

    # Standard library names for the primitive types
    STDLIB_ALIASES = {
        "String.t": STRING,
        "Int.t": INT,
        "Float.t": FLOAT,
        "Bool.t": BOOL,
        "Unit.t": UNIT,
        "Int32.t": INT32,
        "Int64.t": INT64,
        "Nativeint.t": NATIVEINT,
        "Char.t": CHAR,
        "Bytes.t": BYTES,
    }

    # Built-in types whose values are passed as opaque handles: those that take
    # arguments ("int array") and those that do not
    OPAQUE_CONSTRUCTORS = frozenset({"array", "ref", "result", "lazy_t"})
    OPAQUE_BUILTINS = frozenset({"exn", "in_channel", "out_channel", "floatarray"})

    # Pre-compiled regex patterns for performance
    OPTION_PATTERN = re.compile(r"(.+?)\s+option$", re.DOTALL)
    LIST_PATTERN = re.compile(r"(.+?)\s+list$", re.DOTALL)
    STDLIB_OPTION_PATTERN = re.compile(r"(.+?)\s+Option\.t$", re.DOTALL)
    STDLIB_LIST_PATTERN = re.compile(r"(.+?)\s+List\.t$", re.DOTALL)
    APPLICATION_PATTERN = re.compile(rf"(.+?)\s+({TYPE_PATH})$", re.DOTALL)
    TYPE_VAR_PATTERN = re.compile(r"^'[A-Za-z_][\w']*$")
    CUSTOM_TYPE_PATTERN = re.compile(r"^[a-z_][a-z0-9_']*$")
    QUALIFIED_TYPE_PATTERN = re.compile(rf"^(?:[A-Z][\w']*\.)+{LOWER_NAME}$")

    # Words that are not part of an identifier, type variable or polymorphic variant tag
    WORD_PATTERN = re.compile(r"(?<![\w'`])[A-Za-z_][\w']*")
    # Keywords that start an item, and those that open and close a nested block
    ITEM_KEYWORDS = frozenset(
        {"val", "external", "type", "and", "exception", "module", "open", "include", "class"}
    )
    BLOCK_KEYWORDS = frozenset({"sig", "struct", "object"})
    # "type name", "type 'a name", "type ('a, 'b) name", optionally "= body"
    TYPE_HEADER_PATTERN = re.compile(
        rf"^(?:nonrec\s+)?(?P<params>[+\-!]*'[\w']+|_|\([^()]*\))?\s*(?P<name>{LOWER_NAME})"
        r"\s*(?:=\s*(?P<body>.*))?$",
        re.DOTALL,
    )
    LABEL_PATTERN = re.compile(rf"^(\??)\s*({LOWER_NAME})\s*:\s*(.+)$", re.DOTALL)
    OPERATOR_PATTERN = re.compile(r"^\(\s*([^()\s]+)\s*\)\s*:")

    def __init__(self, content: str, filename: str = "<unknown>"):
        self.content = content
        self.filename = filename
        self.lines = content.split("\n")
        # Declarations that were recognised but skipped, for the caller to report
        self.warnings: list[str] = []
        # Every type the file declares, so that a reference to any other name
        # is reported instead of being passed through as an opaque value
        self._declared_types: set[str] = set()
        # "type id = int": alias name -> the type it stands for
        self._aliases: dict[str, IRType] = {}
        # Modules the file declares. One called String hides the standard
        # library's, so String.t can no longer be assumed to be a string.
        self._local_modules: set[str] = set()
        self._clean: str | None = None

    def parse(self) -> IRModule:
        """Parse the content and return an IR module."""
        module_name = Path(self.filename).stem
        self.warnings = []
        self._local_modules = set()
        self._clean, doc_comments = scan(self.content)
        all_items = self._split_items(self._clean)
        module_doc = self._attach_docs(all_items, doc_comments, self._clean)
        items = [
            item
            for item in all_items
            if item.depth == 0 and item.kind in ("val", "external", "type")
        ]

        # Types first: every declared name, then the definitions (aliases must
        # be known before signatures are resolved)
        type_items = []
        for item in items:
            if item.kind != "type":
                continue
            if re.match(r"[^=]*\+=", item.text):
                # "type t += A": constructors added to an extensible type
                self._warn(item.line, "an extension of a type ('+=') is skipped")
                continue
            type_items.append(item)
        headers = [(self._parse_type_header(item.text, item.line), item) for item in type_items]
        self._declared_types = {header[0] for header, _ in headers}
        type_definitions = []
        type_docs: dict[str, str] = {}
        for (name, has_params, body), item in headers:
            if item.doc:
                type_docs[name] = item.doc
            typedef = self._parse_type_definition(name, has_params, body, item.line)
            if typedef:
                typedef.doc = item.doc
                type_definitions.append(typedef)

        functions: list[IRFunction] = []
        for item in items:
            if item.kind not in ("val", "external"):
                continue
            # OCaml lets a signature declare a value twice; the last declaration
            # is the one that counts, even if it cannot be bound
            declared = re.match(rf"\s*({LOWER_NAME})\s*:", item.text)
            if declared:
                functions = [f for f in functions if f.ocaml_name != declared.group(1)]
            func = self._parse_function(item.kind, item.text, item.line)
            if func:
                func.doc = item.doc
                functions.append(func)
        self._make_names_unique(functions)

        for func in functions:
            for param in func.params:
                param.type = self._resolve_aliases(param.type)
            func.return_type = self._resolve_aliases(func.return_type)
        for typedef in type_definitions:
            typedef.fields = {k: self._resolve_aliases(v) for k, v in typedef.fields.items()}
            typedef.variants = {
                k: self._resolve_aliases(v) if v is not None else None
                for k, v in typedef.variants.items()
            }

        return IRModule(
            name=module_name,
            functions=functions,
            type_definitions=type_definitions,
            doc=module_doc,
            warnings=list(self.warnings),
            type_docs=type_docs,
        )

    @staticmethod
    def _attach_docs(
        items: list[_Item], doc_comments: list[tuple[int, int, str]], clean: str
    ) -> str:
        """
        Give each documentation comment to the declaration it describes.

        A comment belongs to a declaration it touches: the one that ends on the
        line above it (or on its own line), or the one that starts on the line
        below it. A blank line separates them. When it touches one on each
        side, it documents the one above, unless that one is already
        documented or does not end on the comment's line, in which case the
        file uses the comment-first style and it documents the one below.

        Returns the documentation of the module itself: a comment at the top of
        the file that touches no declaration.
        """
        module_doc = ""
        for start, end, text in doc_comments:
            before = [item for item in items if item.start < start]
            previous = before[-1] if before else None
            following = next((item for item in items if item.start >= end), None)
            if previous and start < previous.end:
                continue  # inside a declaration: a record field or a constructor

            gap_before = clean[previous.end : start] if previous else ""
            touches_previous = previous is not None and gap_before.count("\n") <= 1
            if previous and previous.kind in ("sig", "struct", "object", "end"):
                # After "end", a comment on a later line describes what follows
                touches_previous = touches_previous and "\n" not in gap_before
            touches_following = (
                following is not None and clean[end : following.start].count("\n") <= 1
            )

            if touches_previous and "\n" not in gap_before and _ends_with_constructor(previous):
                # "| Square  (** not round *)" describes the constructor, not the type
                continue

            target = None
            if touches_previous and touches_following:
                assert previous is not None
                same_line = "\n" not in gap_before
                target = previous if same_line or not previous.doc else following
            elif touches_previous:
                target = previous
            elif touches_following:
                target = following
            elif previous is None and not module_doc:
                module_doc = text

            if target is not None:
                target.doc = f"{target.doc}\n\n{text}" if target.doc else text
        return module_doc

    # ------------------------------------------------------------------
    # Items
    # ------------------------------------------------------------------

    def _line_of(self, offset: int) -> int:
        return self.content.count("\n", 0, offset) + 1

    def _warn(self, line: int, message: str) -> None:
        self.warnings.append(f"line {line}: {message}")

    def _split_items(self, clean: str) -> list[_Item]:
        """
        Cut the file into items, one per keyword that starts or ends a declaration.

        Every item is returned, so that a documentation comment can be matched
        to the declaration next to it. Only "val", "external" and "type" items
        at depth 0 are bound ("and" continues a type); the others that could
        have produced bindings are reported.
        """
        # Every place where an item starts or ends: (offset, end of keyword, word, depth)
        boundaries: list[tuple[int, int, str, int]] = []
        depth = 0
        previous = ""
        for match in self.WORD_PATTERN.finditer(clean):
            word = match.group()
            if word in self.BLOCK_KEYWORDS:
                boundaries.append((match.start(), match.end(), word, depth))
                depth += 1
            elif word == "end":
                depth = max(depth - 1, 0)
                boundaries.append((match.start(), match.end(), word, depth))
            elif word in self.ITEM_KEYWORDS:
                # "module type", "with type" and "and type" do not start a type
                # item, and "(module S)" is a type, not a declaration
                inside_type = word == "type" and previous in ("module", "with", "and", "class")
                packed = word == "module" and clean[: match.start()].rstrip().endswith("(")
                if not inside_type and not packed:
                    boundaries.append((match.start(), match.end(), word, depth))
            previous = word

        items: list[_Item] = []
        last_kind = ""
        for index, (start, keyword_end, word, item_depth) in enumerate(boundaries):
            end = boundaries[index + 1][0] if index + 1 < len(boundaries) else len(clean)
            text = clean[keyword_end:end]
            line = self._line_of(start)
            kind = word
            if item_depth == 0 and word not in self.BLOCK_KEYWORDS and word != "end":
                kind = last_kind if word == "and" else word
                last_kind = kind
            content_end = start + len(clean[start:end].rstrip())
            items.append(_Item(kind, text, line, start, content_end, item_depth))

            if item_depth > 0:
                continue
            if word in ("module", "class"):
                named = re.match(r"\s*((?:type\s+|rec\s+|virtual\s+)*([A-Za-z_][\w']*))", text)
                name = " ".join(named.group(1).split()) if named else ""
                if named and word == "module":
                    self._local_modules.add(named.group(2))
                self._warn(
                    line,
                    f"'{word} {name}' is not supported; the declarations inside it are skipped",
                )
            elif word == "include":
                self._warn(line, "'include' is not supported; what it brings in is skipped")
        return items

    # ------------------------------------------------------------------
    # Type definitions
    # ------------------------------------------------------------------

    def _parse_type_header(self, text: str, line: int) -> tuple[str, bool, str | None]:
        """Split a type item into (name, has type parameters, body or None if abstract)."""
        full_def = " ".join(text.split())
        # A constraint is not part of the definition
        full_def = re.split(r"\bconstraint\b", full_def)[0].strip()
        match = self.TYPE_HEADER_PATTERN.match(full_def)
        if not match:
            raise ParseError(
                f"Error parsing type definition: Invalid type definition: type {full_def}",
                line=line,
            )
        body = match.group("body")
        if body is not None:
            # "type t = M.t = { ... }" re-exports a definition: the last part is the body
            body = _split_top_level(body, "=")[-1].strip()
            body = re.sub(r"^private\s+", "", body)
            if not body:
                raise ParseError(
                    f"Error parsing type definition: Invalid type definition: type {full_def}",
                    line=line,
                )
        return match.group("name"), match.group("params") is not None, body

    def _parse_type_definition(
        self, type_name: str, has_params: bool, type_body: str | None, start_line: int
    ) -> IRTypeDefinition | None:
        """
        Parse the body of a type definition (record or variant).

        Examples:
            type user = { name: string; age: int }
            type result = Ok of string | Error of string
            type status = Success | Failure | Pending

        Abstract types, aliases and types this parser cannot describe (objects,
        polymorphic variants, extensible types) have no definition: values of
        those types are opaque.
        """
        if type_body is None or type_body == "..":
            return None

        try:
            if type_body.startswith("{") and type_body.endswith("}"):
                return self._parse_record_type(type_name, type_body, start_line)
            if type_body.startswith("|") or re.match(r"[A-Z][\w']*(?!\s*\.)(?![\w'])", type_body):
                return self._parse_variant_type(type_name, type_body, start_line)
        except ParseError as e:
            raise ParseError(f"Error parsing type definition: {e.message}", line=start_line)

        # Type alias: signatures that use it are generated for the type it
        # stands for. An alias with parameters, or of something this parser
        # cannot express (a polymorphic variant, an object), stays opaque.
        if not has_params:
            try:
                target = self._parse_type(type_body, start_line)
            except ParseError:
                return None
            # "type table = (string, int) Hashtbl.t" names an opaque type: values
            # keep the name the file gives them
            if target.kind != TypeKind.CUSTOM or target.name in self._declared_types:
                self._aliases[type_name] = target
        return None

    def _parse_member_type(self, type_str: str, line_num: int) -> IRType:
        """
        Parse the type of a record field or constructor argument.

        Values of record and variant types are opaque, so a member whose type
        cannot be described (a function, an inline record) does not stop the
        file from being used; it is kept under its source text.
        """
        try:
            return self._parse_type(type_str, line_num)
        except ParseError:
            return IRType(kind=TypeKind.CUSTOM, name=" ".join(type_str.split()))

    def _parse_record_type(self, type_name: str, type_body: str, line_num: int) -> IRTypeDefinition:
        """
        Parse a record type definition.

        Example: { name: string; mutable age: int; email: string }
        """
        # Remove braces
        inner = type_body[1:-1].strip()

        field_strs = [f for f in _split_top_level(inner, ";") if f]

        fields = {}
        for field_str in field_strs:
            # Match: [mutable] field_name : type
            match = re.match(rf"(?:mutable\s+)?({LOWER_NAME})\s*:\s*(.+)", field_str, re.DOTALL)
            if not match:
                raise ParseError(
                    f"Invalid record field: '{field_str}' in type '{type_name}'", line=line_num
                )

            field_name = match.group(1)
            fields[field_name] = self._parse_member_type(match.group(2).strip(), line_num)

        return IRTypeDefinition(name=type_name, kind=TypeKind.RECORD, fields=fields, doc="")

    def _parse_variant_type(
        self, type_name: str, type_body: str, line_num: int
    ) -> IRTypeDefinition:
        """
        Parse a variant (sum) type definition.

        Examples:
            Ok of string | Error of string
            Success | Failure | Pending
            | Circle of float | Square     (a leading bar is allowed)
        """
        variant_strs = [v for v in _split_top_level(type_body, "|") if v]

        variants: dict[str, IRType | None] = {}
        for variant_str in variant_strs:
            # Match: Constructor, Constructor of type, or Constructor : type (GADT)
            match = re.fullmatch(
                r"([A-Z][\w']*)(?:\s+of\s+(.+)|\s*:\s*(.+))?", variant_str, re.DOTALL
            )
            if not match:
                raise ParseError(
                    f"Invalid variant: '{variant_str}' in type '{type_name}'", line=line_num
                )

            constructor = match.group(1)
            type_str = match.group(2) or match.group(3)

            if type_str:
                variants[constructor] = self._parse_member_type(type_str.strip(), line_num)
            else:
                # Constructor without payload
                variants[constructor] = None

        return IRTypeDefinition(name=type_name, kind=TypeKind.VARIANT, variants=variants, doc="")

    def _resolve_aliases(self, ir_type: IRType, seen: tuple[str, ...] = ()) -> IRType:
        """Replace every reference to a type alias with the type it stands for."""
        if ir_type.kind == TypeKind.CUSTOM and ir_type.name in self._aliases:
            if ir_type.name in seen:  # "type a = b" and "type b = a": leave it opaque
                return ir_type
            return self._resolve_aliases(self._aliases[ir_type.name], seen + (ir_type.name,))
        if ir_type.params:
            params = [self._resolve_aliases(param, seen) for param in ir_type.params]
            return IRType(kind=ir_type.kind, name=ir_type.name, params=params)
        return ir_type

    # ------------------------------------------------------------------
    # Functions
    # ------------------------------------------------------------------

    def _parse_function(self, kind: str, text: str, start_line: int) -> IRFunction | None:
        """
        Parse one "val" or "external" item.

        Returns None, after recording a warning, for a declaration that is
        valid OCaml but cannot be called through the bindings.
        """
        sig = " ".join(text.split())
        if kind == "external":
            # external f : int -> int = "c_name": the C name is not part of the type
            sig = sig.split("=")[0].strip()

        operator = self.OPERATOR_PATTERN.match(sig)
        if operator:
            self._warn(
                start_line,
                f"operator '( {operator.group(1)} )' cannot be given a name in the "
                "bindings; skipped",
            )
            return None

        try:
            return self._parse_signature(f"val {sig}", start_line)
        except _NotAFunctionError as e:
            self._warn(start_line, f"'{e.name}' is a value, not a function; skipped")
            return None

    def _parse_signature(self, sig: str, line_num: int) -> IRFunction:
        """
        Parse a complete function signature.

        Format: val name : type1 -> type2 -> ... -> return_type
        A parameter may be labelled ("x:int") or optional ("?x:int").
        """
        # Match: val function_name : type_signature
        match = re.match(rf"val\s+({LOWER_NAME})\s*:\s*(.+)", sig, re.DOTALL)
        if not match:
            raise ParseError(
                f"Invalid function signature: {sig}",
                line=line_num,
                suggestions=[
                    "Function signatures must be in format: val name : type -> type -> ...",
                    "Check for missing '->' between parameter types",
                ],
            )

        ocaml_name = match.group(1)
        type_sig = match.group(2).strip()

        parts = _split_type(type_sig, "->", line_num)
        if len(parts) == 1:
            # A signature may be grouped as a whole: "(int -> int)"
            parts = _split_type(_strip_enclosing_parens(type_sig), "->", line_num)

        if len(parts) < 2:
            raise _NotAFunctionError(ocaml_name, line_num)

        # All parts except the last are parameters
        param_types = parts[:-1]
        return_type_str = parts[-1]

        # Parse parameter types
        params: list[IRParameter] = []
        used_names: set[str] = set()
        for i, param_type_str in enumerate(param_types):
            # A label gives the parameter its name; an optional argument is
            # passed as an option
            label = self.LABEL_PATTERN.match(param_type_str)
            optional = False
            if label:
                optional = label.group(1) == "?"
                param_name = safe_parameter_name(label.group(2))
                param_type_str = label.group(3)
            else:
                param_name = f"arg{i}" if i > 0 else "input"
            while param_name in used_names:
                param_name += "_"
            used_names.add(param_name)

            try:
                param_type = self._parse_type(param_type_str, line_num)
            except ParseError as e:
                raise ParseError(
                    f"Error parsing parameter {i+1} of function '{ocaml_name}': {e.message}",
                    file_path=e.context.file_path,
                    line=line_num,
                    suggestions=e.suggestions,
                ) from e
            if optional:
                param_type = ir_option(param_type)
            params.append(IRParameter(name=param_name, type=param_type))

        # Parse return type
        try:
            return_type = self._parse_type(return_type_str, line_num)
        except ParseError as e:
            raise ParseError(
                f"Error parsing return type of function '{ocaml_name}': {e.message}",
                file_path=e.context.file_path,
                line=line_num,
                suggestions=e.suggestions,
            ) from e

        # A prime is not valid in a C or Python identifier: f' is bound as f_prime
        name = ocaml_name.replace("'", "_prime")
        return IRFunction(
            name=name, params=params, return_type=return_type, doc="", ocaml_name=ocaml_name
        )

    @staticmethod
    def _make_names_unique(functions: list[IRFunction]) -> None:
        """Give a function whose name was changed a name no other function has."""
        taken = {func.name for func in functions if func.name == func.ocaml_name}
        for func in functions:
            if func.name != func.ocaml_name:
                while func.name in taken:
                    func.name += "_"
                taken.add(func.name)

    # ------------------------------------------------------------------
    # Type expressions
    # ------------------------------------------------------------------

    def _parse_type(self, type_str: str, line_num: int, depth: int = 0) -> IRType:
        """
        Parse a type string into an IRType.

        Supports:
        - Primitives: string, int, float, bool, unit, and the other built-in types
        - Options: 'a option, int option, string option, etc.
        - Lists: 'a list, int list, string list, etc.
        - Tuples: 'a * 'b, int * string, etc.
        - Named types declared in the file, and opaque types such as int array
        """
        type_str = type_str.strip()

        if depth > MAX_TYPE_NESTING:
            raise ParseError(
                f"Type is nested more than {MAX_TYPE_NESTING} levels deep", line=line_num
            )

        # Check for primitive types
        if type_str in self.PRIMITIVE_TYPES:
            return self.PRIMITIVE_TYPES[type_str]
        if type_str in self.STDLIB_ALIASES and self._is_stdlib(type_str):
            return self.STDLIB_ALIASES[type_str]

        if "->" in type_str:
            raise ParseError(f"Unsupported higher-order type: '{type_str}'", line=line_num)

        # Postfix constructors bind to one tuple element unless the tuple is grouped.
        parts = _split_type(type_str, "*", line_num)
        if len(parts) > 1:
            return ir_tuple(*(self._parse_type(part, line_num, depth + 1) for part in parts))

        # Check for option types: "X option"
        option_match = self.OPTION_PATTERN.match(type_str)
        if not option_match and self._is_stdlib("Option.t"):
            option_match = self.STDLIB_OPTION_PATTERN.match(type_str)
        if option_match:
            inner_type_str = option_match.group(1).strip()
            inner_type = self._parse_type(inner_type_str, line_num, depth + 1)
            return ir_option(inner_type)

        # Check for list types: "X list"
        list_match = self.LIST_PATTERN.match(type_str)
        if not list_match and self._is_stdlib("List.t"):
            list_match = self.STDLIB_LIST_PATTERN.match(type_str)
        if list_match:
            inner_type_str = list_match.group(1).strip()
            inner_type = self._parse_type(inner_type_str, line_num, depth + 1)
            return ir_list(inner_type)

        # Any other constructor applied to arguments: "int array", "'a tree",
        # "(string, int) Hashtbl.t". The value is opaque, so the arguments do
        # not matter.
        application = self.APPLICATION_PATTERN.match(type_str)
        if application and (
            self._is_known_type(application.group(2))
            or application.group(2) in self.OPAQUE_CONSTRUCTORS
        ):
            return IRType(kind=TypeKind.CUSTOM, name=application.group(2))

        if "," in type_str:
            raise ParseError(f"Unsupported multi-argument type: '{type_str}'", line=line_num)

        # Grouping is not nesting, so the depth is passed on unchanged
        inner = _strip_enclosing_parens(type_str)
        if inner != type_str:
            return self._parse_type(inner, line_num, depth)

        # Check for type variables: 'a, 'b, 'key, etc.
        if self.TYPE_VAR_PATTERN.match(type_str):
            # Type variables represent generic/polymorphic types
            # For now, treat them as a special primitive
            return ir_primitive(type_str)

        # A type from another module (Foo.t) is opaque
        if self.QUALIFIED_TYPE_PATTERN.match(type_str):
            return IRType(kind=TypeKind.CUSTOM, name=type_str)

        # Check for custom named types (records, variants, or type aliases)
        # These are identifiers that don't match primitives
        if self.CUSTOM_TYPE_PATTERN.match(type_str):
            if not self._is_known_type(type_str):
                suggestions = [s for s in suggest_type_fix(type_str) if s.startswith("Did you")]
                suggestions.append(
                    f"If '{type_str}' is your own type, declare it in this file: type {type_str}"
                )
                suggestions.append(
                    "Built-in types: int, float, bool, string, bytes, char, unit, "
                    "int32, int64, nativeint"
                )
                raise ParseError(
                    message=f"Unknown type: '{type_str}'",
                    file_path=Path(self.filename) if self.filename != "<unknown>" else None,
                    line=line_num,
                    suggestions=suggestions,
                )
            # A reference to a type declared in this file
            return IRType(kind=TypeKind.CUSTOM, name=type_str)

        # If we reach here, it's an unsupported type
        suggestions = suggest_type_fix(type_str)
        raise ParseError(
            message=f"Unsupported type: '{type_str}'",
            file_path=Path(self.filename) if self.filename != "<unknown>" else None,
            line=line_num,
            suggestions=suggestions,
        )

    def _is_stdlib(self, qualified_name: str) -> bool:
        """True unless the file declares a module that hides the standard library's."""
        return qualified_name.split(".")[0] not in self._local_modules

    def _is_known_type(self, name: str) -> bool:
        """True for a type declared in the file, a qualified name, or an opaque built-in."""
        return name in self._declared_types or name in self.OPAQUE_BUILTINS or "." in name

    @classmethod
    def parse_file(cls, path: Path) -> IRModule:
        """Parse a .mli file."""
        data = path.read_bytes()
        try:
            content = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            # OCaml sources may be in Latin-1; only comments and strings can differ
            content = data.decode("latin-1")
        # As reading in text mode does: line numbers count "\n"
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        parser = cls(content, str(path))
        return parser.parse()

    @classmethod
    def parse_string(cls, content: str, filename: str = "<string>") -> IRModule:
        """Parse a string containing OCaml interface code."""
        parser = cls(content, filename)
        return parser.parse()


class _NotAFunctionError(ParseError):
    """A value declared without an arrow, such as "val version : string"."""

    def __init__(self, name: str, line: int):
        super().__init__(
            f"Function '{name}' must have at least one parameter and return type", line=line
        )
        self.name = name


def parse_mli_file(path: Path) -> IRModule:
    """Convenience function to parse a .mli file."""
    return OCamlParser.parse_file(path)


def parse_mli_string(content: str) -> IRModule:
    """Convenience function to parse a string."""
    return OCamlParser.parse_string(content)
