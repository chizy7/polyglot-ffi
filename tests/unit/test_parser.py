"""
Unit tests for OCaml parser.
"""

import pytest

from polyglot_ffi.ir.types import (
    INT,
    STRING,
    TypeKind,
    ir_list,
    ir_option,
    ir_primitive,
    ir_tuple,
)
from polyglot_ffi.parsers.ocaml import OCamlParser, ParseError


class TestOCamlParser:
    """Test OCaml .mli parser."""

    def test_parse_simple_function(self):
        """Test parsing a simple function with primitive types."""
        content = """
val encrypt : string -> string
(** Encrypt a string *)
"""
        parser = OCamlParser(content)
        module = parser.parse()

        assert len(module.functions) == 1
        func = module.functions[0]

        assert func.name == "encrypt"
        assert len(func.params) == 1
        assert func.params[0].type.name == "string"
        assert func.return_type.name == "string"

    def test_parse_multiple_parameters(self):
        """Test parsing function with multiple parameters."""
        content = """
val add : int -> int -> int
"""
        parser = OCamlParser(content)
        module = parser.parse()

        assert len(module.functions) == 1
        func = module.functions[0]

        assert func.name == "add"
        assert len(func.params) == 2
        assert func.params[0].type.name == "int"
        assert func.params[1].type.name == "int"
        assert func.return_type.name == "int"

    def test_parse_different_types(self):
        """Test parsing functions with different primitive types."""
        content = """
val string_func : string -> string
val int_func : int -> int
val float_func : float -> float
val bool_func : bool -> bool
val unit_func : unit -> unit
"""
        parser = OCamlParser(content)
        module = parser.parse()

        assert len(module.functions) == 5

        assert module.functions[0].name == "string_func"
        assert module.functions[0].return_type.name == "string"

        assert module.functions[1].name == "int_func"
        assert module.functions[1].return_type.name == "int"

        assert module.functions[2].name == "float_func"
        assert module.functions[2].return_type.name == "float"

        assert module.functions[3].name == "bool_func"
        assert module.functions[3].return_type.name == "bool"

        assert module.functions[4].name == "unit_func"
        assert module.functions[4].return_type.name == "unit"

    def test_parse_with_documentation(self):
        """Test parsing function with documentation comment."""
        content = """
val greet : string -> string
(** Greet someone by name *)
"""
        parser = OCamlParser(content)
        module = parser.parse()

        assert len(module.functions) == 1
        # Note: Documentation extraction is parsed but not stored in IR initially

    def test_parse_multiline_signature(self):
        """Test parsing function signature split across multiple lines."""
        content = """
val complex_function : string -> int -> float -> bool
"""
        parser = OCamlParser(content)
        module = parser.parse()

        assert len(module.functions) == 1
        func = module.functions[0]

        assert func.name == "complex_function"
        assert len(func.params) == 3
        assert func.return_type.name == "bool"

    def test_parse_multiple_functions(self):
        """Test parsing multiple functions in one file."""
        content = """
val encrypt : string -> string
(** Encrypt a string *)

val decrypt : string -> string
(** Decrypt a string *)

val hash : string -> int
(** Generate hash *)
"""
        parser = OCamlParser(content)
        module = parser.parse()

        assert len(module.functions) == 3
        assert module.functions[0].name == "encrypt"
        assert module.functions[1].name == "decrypt"
        assert module.functions[2].name == "hash"

    def test_unknown_type_error(self):
        """A type that is neither built in nor declared in the file is an error."""
        content = """
val process : custom_type -> string
"""
        with pytest.raises(ParseError) as exc_info:
            OCamlParser(content).parse()

        error = exc_info.value
        assert "Unknown type: 'custom_type'" in error.message
        assert "parameter 1 of function 'process'" in error.message
        assert error.context.line == 2
        assert any("type custom_type" in s for s in error.suggestions)

    def test_declared_type_is_a_custom_type(self):
        content = """
type custom_type
val process : custom_type -> string
"""
        func = OCamlParser(content).parse().functions[0]
        assert func.params[0].type.kind == TypeKind.CUSTOM
        assert func.params[0].type.name == "custom_type"

    def test_invalid_signature_error(self):
        """Test that invalid signatures raise ParseError."""
        content = """
val invalid
"""
        parser = OCamlParser(content)

        with pytest.raises(ParseError) as exc_info:
            parser.parse()

        assert "Invalid function signature" in str(exc_info.value)

    def test_empty_file(self):
        """Test parsing empty file."""
        content = ""
        parser = OCamlParser(content)
        module = parser.parse()

        assert len(module.functions) == 0

    def test_comments_ignored(self):
        """Test that regular comments are ignored."""
        content = """
(* This is a comment *)
val test : string -> string
(* Another comment *)
"""
        parser = OCamlParser(content)
        module = parser.parse()

        assert len(module.functions) == 1
        assert module.functions[0].name == "test"


class TestOCamlParserTypeDefinitions:
    """Test parsing type definitions."""

    def test_invalid_type_definition_malformed(self):
        """Test malformed type definition."""
        # This should trigger line 154 - has "type" and "=" but invalid format
        # The regex expects: type name = definition
        # This has "=" but no valid name before it
        content = """
type = invalid_format
"""
        parser = OCamlParser(content)

        with pytest.raises(ParseError) as exc_info:
            parser.parse()

        assert "Invalid type definition" in str(exc_info.value)

    def test_parameter_parsing_error_with_mock(self):
        """Test error handling when parsing parameter types fails."""

        content = """
val test : string -> int
"""
        parser = OCamlParser(content)

        # Mock _parse_type to raise ParseError for the first parameter
        original_parse_type = parser._parse_type
        call_count = [0]

        def mock_parse_type(type_str, line_num):
            call_count[0] += 1
            # Raise error on first call (first parameter)
            if call_count[0] == 1:
                raise ParseError("Mocked parse error", line=line_num)
            return original_parse_type(type_str, line_num)

        parser._parse_type = mock_parse_type

        with pytest.raises(ParseError) as exc_info:
            parser.parse()

        # Should contain error about parsing parameter
        assert "Error parsing parameter" in str(exc_info.value)

    def test_type_alias(self):
        """Test parsing type aliases."""
        content = """
type my_int = int
"""
        parser = OCamlParser(content)
        # Type aliases are skipped for now
        module = parser.parse()
        # Should not fail, but alias won't be in type_definitions
        assert len(module.type_definitions) == 0

    def test_invalid_record_field(self):
        """Test that invalid record fields raise ParseError."""
        content = """
type user = { invalid_syntax }
"""
        parser = OCamlParser(content)

        with pytest.raises(ParseError) as exc_info:
            parser.parse()

        assert "Invalid record field" in str(exc_info.value)

    def test_invalid_variant(self):
        """Test that invalid variant constructors raise ParseError."""
        content = """
type result = | 123invalid | Error
"""
        parser = OCamlParser(content)

        with pytest.raises(ParseError) as exc_info:
            parser.parse()

        assert "Invalid variant" in str(exc_info.value)


class TestOCamlParserFunctionEdgeCases:
    """Test edge cases in function parsing."""

    def test_function_with_inline_documentation(self):
        """Test parsing function with inline documentation."""
        content = """
val greet : string -> (** name parameter **) string
"""
        parser = OCamlParser(content)
        module = parser.parse()

        # Should parse successfully despite inline doc
        assert len(module.functions) == 1
        assert module.functions[0].name == "greet"

    def test_invalid_parameter_type(self):
        """A misspelled built-in type is reported with the likely correction."""
        content = """
val process : str -> string
"""
        with pytest.raises(ParseError) as exc_info:
            OCamlParser(content).parse()

        assert "Unknown type: 'str'" in exc_info.value.message
        assert "string" in exc_info.value.suggestions[0]

    def test_invalid_return_type_in_function(self):
        """Test error parsing return type."""
        # Create an invalid type that will trigger unsupported type error
        content = """
val test : string -> (((invalid
"""
        parser = OCamlParser(content)

        with pytest.raises(ParseError):
            parser.parse()


class TestOCamlParserClassMethods:
    """Test class methods."""

    def test_parse_string_class_method(self):
        """Test parse_string class method."""
        content = """
val test : string -> string
"""
        module = OCamlParser.parse_string(content, "test.mli")

        assert len(module.functions) == 1
        assert module.functions[0].name == "test"

    def test_parse_string_with_default_filename(self):
        """Test parse_string with default filename."""
        content = """
val greet : string -> string
"""
        module = OCamlParser.parse_string(content)

        assert len(module.functions) == 1


class TestConvenienceFunctions:
    """Test convenience functions."""

    def test_parse_mli_string(self):
        """Test parse_mli_string convenience function."""
        from polyglot_ffi.parsers.ocaml import parse_mli_string

        content = """
val add : int -> int -> int
"""
        module = parse_mli_string(content)

        assert len(module.functions) == 1
        assert module.functions[0].name == "add"


class TestTypeAliasesAndBuiltins:
    """Aliases are resolved, and every name must be built in or declared."""

    def parse(self, content: str):
        return OCamlParser(content).parse()

    def test_alias_of_a_primitive_is_resolved(self):
        module = self.parse("type id = int\nval bump : id -> id\n")

        func = module.functions[0]
        assert func.params[0].type == INT
        assert func.return_type == INT
        assert module.type_definitions == []

    def test_alias_may_be_declared_after_its_use(self):
        module = self.parse("val bump : id -> id\ntype id = int\n")

        assert module.functions[0].params[0].type == INT

    def test_alias_inside_containers_and_chains(self):
        content = """
type id = int
type ids = id list
type key = id
type entry = key * string option
val f : ids -> entry list -> key option
"""
        func = self.parse(content).functions[0]

        assert func.params[0].type == ir_list(INT)
        assert func.params[1].type == ir_list(ir_tuple(INT, ir_option(STRING)))
        assert func.return_type == ir_option(INT)

    def test_alias_of_a_record_refers_to_the_record(self):
        content = """
type user = { name : string }
type person = user
val f : person -> person list
"""
        func = self.parse(content).functions[0]

        assert (func.params[0].type.kind, func.params[0].type.name) == (TypeKind.CUSTOM, "user")
        assert func.return_type.params[0].name == "user"

    def test_alias_in_record_fields_is_resolved(self):
        module = self.parse("type id = int\ntype user = { uid : id; tags : id list }\n")

        fields = module.type_definitions[0].fields
        assert fields["uid"] == INT
        assert fields["tags"] == ir_list(INT)

    @pytest.mark.parametrize("body", ["int array", "(string, int) Hashtbl.t", "Foo.t"])
    def test_alias_of_an_inexpressible_type_stays_opaque(self, body):
        """Such a value can still be passed around as a handle."""
        func = self.parse(f"type table = {body}\nval f : table -> table\n").functions[0]

        assert (func.params[0].type.kind, func.params[0].type.name) == (TypeKind.CUSTOM, "table")

    def test_cyclic_aliases_do_not_loop(self):
        func = self.parse("type a = b\ntype b = a\nval f : a -> b\n").functions[0]

        assert func.params[0].type.kind == TypeKind.CUSTOM

    def test_abstract_and_parameterless_declarations_are_known(self):
        content = """
type t
type u = U
type v = V
and w = W
val f : t -> u -> v -> w
"""
        func = self.parse(content).functions[0]

        assert [p.type.name for p in func.params] == ["t", "u", "v"]
        assert func.return_type.name == "w"

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("int32", ir_primitive("int32")),
            ("int64", ir_primitive("int64")),
            ("nativeint", ir_primitive("nativeint")),
            ("char", ir_primitive("char")),
            ("bytes", ir_primitive("bytes")),
        ],
    )
    def test_builtin_types_are_primitives(self, name, expected):
        func = self.parse(f"val f : {name} -> {name} list\n").functions[0]

        assert func.params[0].type == expected
        assert func.return_type == ir_list(expected)

    @pytest.mark.parametrize("name", ["int63", "uint", "array", "result", "str", "option"])
    def test_undeclared_names_are_rejected(self, name):
        with pytest.raises(ParseError, match=f"Unknown type: '{name}'"):
            self.parse(f"val f : int -> {name}\n")

    def test_unknown_type_inside_a_container_is_rejected(self):
        with pytest.raises(ParseError, match="Unknown type: 'thing'"):
            self.parse("val f : (int * thing option) list -> int\n")

    def test_last_declaration_of_a_repeated_value_wins(self):
        """OCaml accepts a value declared twice in a signature; the last one counts."""
        module = self.parse("val f : int -> int\nval g : int -> int\nval f : string -> string\n")

        assert [func.name for func in module.functions] == ["g", "f"]
        assert module.functions[1].params[0].type == STRING


def parse(content: str):
    return OCamlParser(content).parse()


def signatures(module) -> list[str]:
    """Each function as "name(param:type, ...) -> type", for compact assertions."""
    return [
        f"{f.name}({', '.join(f'{p.name}:{p.type}' for p in f.params)}) -> {f.return_type}"
        for f in module.functions
    ]


class TestDeclarationLayout:
    """A declaration is the same however it is laid out (#66)."""

    @pytest.mark.parametrize(
        "content",
        [
            "val f : int -> string -> bool",
            "val f :\n  int ->\n  string ->\n  bool\n",
            "val f : int\n  -> string\n  -> bool\n",
            "val f\n  : int\n  -> string\n\n  -> bool\n",
            "val\tf\t:\tint -> string -> bool",
            "   val   f:int->string->bool   ",
            "val f : int ->\r\n  string -> bool\r\n",
        ],
    )
    def test_function_layouts(self, content):
        assert signatures(parse(content)) == ["f(input:int, arg1:string) -> bool"]

    def test_several_declarations_on_one_line(self):
        module = parse("val f : int -> int val g : string -> string type t val h : t -> t")

        assert [f.name for f in module.functions] == ["f", "g", "h"]

    @pytest.mark.parametrize(
        "content",
        [
            "type user = { name : string; age : int }",
            "type user = {\n  name : string;\n  age : int;\n}\n",
            "type user =\n  { name : string\n  ; age : int\n  }\n",
            "type user = {name:string;age:int}",
        ],
    )
    def test_record_layouts(self, content):
        typedef = parse(content).type_definitions[0]

        assert typedef.kind == TypeKind.RECORD
        assert typedef.fields == {"name": STRING, "age": INT}

    @pytest.mark.parametrize(
        "content",
        [
            "type shape = Circle | Square of int",
            "type shape =\n  | Circle\n  | Square of int\n",
            "type shape =\n    Circle\n  | Square of int\n",
            "type shape = | Circle | Square of int",
        ],
    )
    def test_variant_layouts(self, content):
        typedef = parse(content).type_definitions[0]

        assert typedef.kind == TypeKind.VARIANT
        assert typedef.variants == {"Circle": None, "Square": INT}

    def test_line_numbers_point_at_the_declaration(self):
        content = "val ok : int -> int\n\n(* note *)\nval bad :\n  int ->\n  nonsense\n"

        with pytest.raises(ParseError, match="Unknown type: 'nonsense'") as error:
            parse(content)
        assert error.value.context.line == 4


class TestCommentsAndAttributes:
    """Nothing inside a comment, attribute or string is a declaration (#67)."""

    def test_commented_out_declarations_are_ignored(self):
        content = """
(*
val hidden : int -> int
*)
(* val also_hidden : int -> int *)
val f : int -> int
"""
        assert [f.name for f in parse(content).functions] == ["f"]

    def test_nested_comments_and_strings_in_comments(self):
        content = """
(* outer (* inner *) val a : int -> int *)
(* a string with a comment end "*)" val b : int -> int *)
(* the character '"' does not open a string *)
val f : int -> int
"""
        assert [f.name for f in parse(content).functions] == ["f"]

    def test_doc_comments_do_not_become_part_of_the_type(self):
        content = """
(** Before. *)
val f : int -> int
(** After, with a val in it: val g : int -> int *)

val h : int -> (** in the middle *) int
"""
        assert signatures(parse(content)) == ["f(input:int) -> int", "h(input:int) -> int"]

    def test_comment_inside_a_record(self):
        content = "type user = { name : string; (* the name; really *) age : int }"

        assert parse(content).type_definitions[0].fields == {"name": STRING, "age": INT}

    def test_comment_inside_a_variant(self):
        content = "type t =\n  | A (* first | not a constructor *)\n  | B of int\n"

        assert parse(content).type_definitions[0].variants == {"A": None, "B": INT}

    @pytest.mark.parametrize(
        "content",
        [
            'val f : int -> int [@@deprecated "x"]',
            'val f : int -> int [@@ocaml.deprecated "use [g] instead; val g : int -> int"]',
            "val f : (int [@untagged]) -> int",
            '[@@@ocaml.warning "-32"]\nval f : int -> int',
            "val f : int -> int [@@deriving show { with_path = false }]",
        ],
    )
    def test_attributes_are_ignored(self, content):
        assert signatures(parse(content)) == ["f(input:int) -> int"]

    def test_unclosed_comment_is_an_error(self):
        with pytest.raises(ParseError, match="Comment is never closed") as error:
            parse("val f : int -> int\n(* never closed\nval g : int -> int\n")
        assert error.value.context.line == 2

    def test_string_literals_do_not_end_early(self):
        content = 'external f : int -> int = "a\\"b val g : int -> int"\nval h : int -> int\n'

        assert [f.name for f in parse(content).functions] == ["f", "h"]

    @pytest.mark.parametrize(
        "content",
        [
            'val f : int -> int [@@deprecated "never closed',
            "val f : int -> int [@@deprecated",
            'external f : int -> int = "x',
        ],
    )
    def test_unfinished_attribute_or_string_at_the_end(self, content):
        assert signatures(parse(content)) == ["f(input:int) -> int"]

    def test_type_without_a_body_after_the_equals_sign(self):
        with pytest.raises(ParseError, match="Invalid type definition: type t ="):
            parse("type t =\nval f : int -> int\n")

    @pytest.mark.parametrize(
        "comment",
        [
            '(* {| " |} *)',
            '(* {id| " *) |id} *)',
            r"""(* the character '"' and '\'' and '\n' *)""",
            "(* don't stop at an apostrophe *)",
            '(* "(*" *)',
        ],
    )
    def test_literals_inside_comments(self, comment):
        content = f"val f : int -> int\n{comment}\nval g : int -> int\n"

        assert [f.name for f in parse(content).functions] == ["f", "g"]

    @pytest.mark.parametrize(
        "attribute",
        [
            '[@@deprecated "x" (* [ *)]',
            '[@@deprecated "x" (* ] *)]',
            "[@foo '[']",
            "[@foo ']']",
            "[@@foo {| [ |}]",
            '[@@foo "]" [1; 2] (* (* ] *) *) \'"\']',
        ],
    )
    def test_brackets_inside_comments_and_literals_in_attributes(self, attribute):
        """An attribute must end where OCaml ends it, or the rest of the file is lost."""
        content = f"val f : int -> int {attribute}\nval g : int -> int\n"

        assert signatures(parse(content)) == ["f(input:int) -> int", "g(input:int) -> int"]

    def test_quoted_string_outside_a_comment(self):
        content = "external f : int -> int = {|c_f val x : int -> int|}\nval g : int -> int\n"

        assert [f.name for f in parse(content).functions] == ["f", "g"]

    @pytest.mark.parametrize(
        "content",
        [
            "val f : int -> int\n;;\nval g : int -> int\n",
            "val f : int -> int;; val g : int -> int;;",
            "type t = A | B;;\nval f : t -> int ;;\nval g : int -> int\n",
        ],
    )
    def test_double_semicolon_separators(self, content):
        assert [f.name for f in parse(content).functions] == ["f", "g"]

    def test_positions_are_preserved(self):
        from polyglot_ffi.parsers.ocaml import strip_comments

        content = 'val f : int (* c\n c *) -> "s" [@a "]"] int\n'
        cleaned = strip_comments(content)

        assert len(cleaned) == len(content)
        assert cleaned.count("\n") == content.count("\n")
        assert cleaned.split() == ["val", "f", ":", "int", "->", '"', '"', "int"]


class TestSkippedAndUnsupportedDeclarations:
    """Nothing is dropped silently, and nothing is taken for what it is not (#70)."""

    def test_nested_module_contents_are_not_hoisted(self):
        content = """
module M : sig
  type t
  val inner : t -> int
  module N : sig val deeper : int -> int end
end
val outer : int -> int
"""
        module = parse(content)

        assert [f.name for f in module.functions] == ["outer"]
        assert module.warnings == [
            "line 2: 'module M' is not supported; the declarations inside it are skipped"
        ]

    def test_module_types_functors_and_constraints(self):
        content = """
module type S = sig
  type t
  val x : t -> t
end
module F (X : S) : S with type t = X.t and type u = int
type u = int
val g : u -> u
"""
        module = parse(content)

        assert signatures(module) == ["g(input:int) -> int"]
        assert [w.split(":")[0] for w in module.warnings] == ["line 2", "line 6"]
        assert "'module type S'" in module.warnings[0]
        assert "'module F'" in module.warnings[1]

    def test_classes_and_includes_are_reported(self):
        content = "class c : object method m : int end\ninclude Other\nval g : int -> int\n"
        module = parse(content)

        assert [f.name for f in module.functions] == ["g"]
        assert "'class c' is not supported" in module.warnings[0]
        assert "'include' is not supported" in module.warnings[1]

    def test_exceptions_and_opens_are_skipped_quietly(self):
        module = parse("open Stdlib\nexception Boom of string\nval g : int -> int\n")

        assert [f.name for f in module.functions] == ["g"]
        assert module.warnings == []

    def test_constant_replaces_an_earlier_function_of_the_same_name(self):
        """The last declaration counts, so the earlier signature must not be bound."""
        module = parse("val f : int -> int\nval g : int -> int\nval f : string\n")

        assert [f.name for f in module.functions] == ["g"]
        assert module.warnings == ["line 3: 'f' is a value, not a function; skipped"]

    def test_function_replaces_an_earlier_constant(self):
        module = parse("val f : string\nval f : int -> int\n")

        assert signatures(module) == ["f(input:int) -> int"]

    def test_external_is_a_function(self):
        module = parse('external f : int -> string -> int = "c_f" "c_f_native" [@@noalloc]')

        assert signatures(module) == ["f(input:int, arg1:string) -> int"]

    def test_constant_is_skipped_with_a_warning(self):
        module = parse("val version : string\nval f : int -> int\n")

        assert [f.name for f in module.functions] == ["f"]
        assert module.warnings == ["line 1: 'version' is a value, not a function; skipped"]

    def test_operator_is_skipped_with_a_warning(self):
        module = parse("val ( + ) : int -> int -> int\nval (<|>) : int -> int -> int\n")

        assert module.functions == []
        assert "operator '( + )'" in module.warnings[0]
        assert "operator '( <|> )'" in module.warnings[1]

    def test_types_joined_by_and(self):
        content = "type a = A | B\nand b = { x : a }\nand c\nval f : a -> b -> c\n"
        module = parse(content)

        assert [t.name for t in module.type_definitions] == ["a", "b"]
        assert signatures(module) == ["f(input:a, arg1:b) -> c"]

    @pytest.mark.parametrize(
        ("definition", "kind"),
        [
            ("type s = A", TypeKind.VARIANT),
            ("type s = A of int", TypeKind.VARIANT),
            ("type s = { mutable name : string; age : int }", TypeKind.RECORD),
            ("type 'a s = { v : 'a }", TypeKind.RECORD),
            ("type ('a, 'b) s = Left of 'a | Right of 'b", TypeKind.VARIANT),
            ("type +'a s = Nil | Cons of 'a * 'a s", TypeKind.VARIANT),
            ("type s = Other.t = { x : int }", TypeKind.RECORD),
            ("type s = private A | B", TypeKind.VARIANT),
            ("type s = A : int -> s | B : s", TypeKind.VARIANT),
            ("type s = A of { x : int; y : int } | B", TypeKind.VARIANT),
            ("type s = { f : int -> int; g : 'a. 'a -> 'a }", TypeKind.RECORD),
        ],
    )
    def test_type_definitions_that_were_rejected(self, definition, kind):
        module = parse(f"{definition}\nval f : int -> int\n")

        assert [(t.name, t.kind) for t in module.type_definitions] == [("s", kind)]

    @pytest.mark.parametrize(
        "definition",
        [
            "type s",
            "type s = [ `Red | `Blue ]",
            "type s = [> `Red | `Blue of int ]",
            "type s = < m : int; .. >",
            "type s = ..",
            "type s = private int",
            "type 'a s = 'a list",
            "type s = int -> int",
            "type s = Foo.t",
            "type s = (module Printable)",
            "type s = int constraint s = int",
        ],
    )
    def test_types_without_a_definition_are_usable(self, definition):
        """The type has no fields or constructors to describe, but it can be referred to."""
        module = parse(f"{definition}\nval f : s -> int\n")

        assert module.type_definitions == []
        assert len(module.functions) == 1

    def test_private_alias_is_resolved(self):
        assert signatures(parse("type t = private int\nval f : t -> t\n")) == [
            "f(input:int) -> int"
        ]

    def test_type_extension_is_skipped_with_a_warning(self):
        module = parse("type t = ..\ntype t += A | B of int\nval f : t -> int\n")

        assert module.warnings == ["line 2: an extension of a type ('+=') is skipped"]
        assert [f.name for f in module.functions] == ["f"]

    def test_invalid_declaration_is_still_an_error(self):
        with pytest.raises(ParseError, match="Invalid function signature: val Bad : int"):
            parse("val Bad : int -> int\n")
        with pytest.raises(ParseError, match="Invalid record field"):
            parse("type t = { Bad : int }\n")
        with pytest.raises(ParseError, match="Invalid variant: 'b'"):
            parse("type t = A | b\n")


class TestNamesAndArguments:
    """Primes, labels and optional arguments (#70)."""

    def test_prime_in_a_name(self):
        func = parse("val f' : int -> int\n").functions[0]

        assert (func.name, func.ocaml_name) == ("f_prime", "f'")

    def test_prime_does_not_take_another_functions_name(self):
        module = parse("val f' : int -> int\nval f_prime : int -> int\n")

        assert [(f.name, f.ocaml_name) for f in module.functions] == [
            ("f_prime_", "f'"),
            ("f_prime", "f_prime"),
        ]

    def test_labels_name_the_parameters(self):
        module = parse("val f : x:int -> y:string -> bool -> last:float -> int\n")

        assert signatures(module) == ["f(x:int, y:string, arg2:bool, last:float) -> int"]

    def test_optional_argument_is_an_option(self):
        module = parse("val f : ?x:int -> ?name:string list -> unit -> int\n")

        assert signatures(module) == ["f(x:int option, name:string list option, arg2:unit) -> int"]

    def test_labels_with_spaces_and_tuples(self):
        module = parse("val f : pair : (int * string) -> items:int list -> int\n")

        assert signatures(module) == ["f(pair:(int * string), items:int list) -> int"]

    def test_labels_that_cannot_be_parameter_names(self):
        module = parse("val f : from:int -> int:int -> keep:int -> _x:int -> x':int -> int\n")

        assert [p.name for p in module.functions[0].params] == [
            "from_",
            "int_",
            "keep_",
            "x",
            "x_prime",
        ]

    def test_repeated_parameter_names_are_made_unique(self):
        module = parse("val f : int -> input:int -> arg2:int -> int -> x:int -> _x:int -> int\n")

        assert [p.name for p in module.functions[0].params] == [
            "input",
            "input_",
            "arg2",
            "arg3",
            "x",
            "x_",
        ]

    @pytest.mark.parametrize("variable", ["'key", "'a1", "'A", "'_weak1", "'a'"])
    def test_type_variable_names(self, variable):
        func = parse(f"val id : {variable} -> {variable} list\n").functions[0]

        assert func.params[0].type == ir_primitive(variable)


class TestOpaqueTypes:
    """Types that cannot be converted are passed as named, opaque values."""

    @pytest.mark.parametrize(
        ("type_str", "name"),
        [
            ("int array", "array"),
            ("string ref", "ref"),
            ("(int, string) result", "result"),
            ("int Lazy.t", "Lazy.t"),
            ("(string, int) Hashtbl.t", "Hashtbl.t"),
            ("Buffer.t", "Buffer.t"),
            ("Stdlib.Buffer.t", "Stdlib.Buffer.t"),
            ("exn", "exn"),
            ("int tree", "tree"),
            ("(int, string list) both", "both"),
        ],
    )
    def test_opaque_type(self, type_str, name):
        content = f"type 'a tree\ntype ('a, 'b) both\nval f : {type_str} -> {type_str} option\n"
        func = parse(content).functions[0]

        assert (func.params[0].type.kind, func.params[0].type.name) == (TypeKind.CUSTOM, name)
        assert func.return_type == ir_option(func.params[0].type)

    @pytest.mark.parametrize(
        ("type_str", "expected"),
        [
            ("String.t", STRING),
            ("Int.t", INT),
            ("Bytes.t", ir_primitive("bytes")),
            ("Int64.t", ir_primitive("int64")),
            ("int List.t", ir_list(INT)),
            ("string Option.t", ir_option(STRING)),
            ("String.t list option", ir_option(ir_list(STRING))),
        ],
    )
    def test_standard_library_names(self, type_str, expected):
        assert parse(f"val f : {type_str} -> int\n").functions[0].params[0].type == expected

    @pytest.mark.parametrize(
        ("declaration", "type_str", "name"),
        [
            ("module String : sig type t = int end", "String.t", "String.t"),
            ("module String = Other", "String.t", "String.t"),
            ("module rec Int : sig type t end", "Int.t", "Int.t"),
            ("module List : sig type 'a t end", "int List.t", "List.t"),
            ("module Option : sig type 'a t end", "int Option.t", "Option.t"),
        ],
    )
    def test_local_module_hides_the_standard_library(self, declaration, type_str, name):
        """String.t is only a string if String is the standard library's module."""
        func = parse(f"{declaration}\nval f : {type_str} -> int\n").functions[0]

        assert (func.params[0].type.kind, func.params[0].type.name) == (TypeKind.CUSTOM, name)

    def test_other_standard_library_modules_are_unaffected(self):
        content = "module String : sig type t end\nval f : Int.t -> bool List.t -> string\n"

        assert signatures(parse(content)) == ["f(input:int, arg1:bool list) -> string"]

    def test_alias_of_an_opaque_type_keeps_its_own_name(self):
        func = parse("type table = (string, int) Hashtbl.t\nval f : table -> int\n").functions[0]

        assert func.params[0].type.name == "table"

    @pytest.mark.parametrize("type_str", ["int unknown", "(int, string) unknown", "int int"])
    def test_unknown_constructor_is_rejected(self, type_str):
        with pytest.raises(ParseError):
            parse(f"val f : {type_str} -> int\n")


def docs(content: str) -> dict[str, str]:
    return {f.name: f.doc for f in parse(content).functions}


class TestDocComments:
    """A (** *) comment reaches the declaration it describes (#69)."""

    def test_comment_after_the_declaration(self):
        """The layout that `polyglot-ffi init` writes."""
        content = """
val greet : string -> string
(** Greet someone by name *)

val add : int -> int -> int
(** Add two integers *)
"""
        assert docs(content) == {"greet": "Greet someone by name", "add": "Add two integers"}

    def test_comment_before_the_declaration(self):
        content = """
(** Greet someone by name *)
val greet : string -> string

(** Add two integers *)
val add : int -> int -> int
"""
        assert docs(content) == {"greet": "Greet someone by name", "add": "Add two integers"}

    def test_comment_on_the_same_line(self):
        content = "val a : int -> int (** A *)\nval b : int -> int  (** B *)\n"

        assert docs(content) == {"a": "A", "b": "B"}

    def test_comments_before_each_declaration_without_blank_lines(self):
        """Each comment touches two declarations; none may slide to the one above."""
        content = """
(** A *)
val a : int -> int
(** B *)
val b : int -> int
(** C *)
val c : int -> int
"""
        assert docs(content) == {"a": "A", "b": "B", "c": "C"}

    def test_comments_after_each_declaration_without_blank_lines(self):
        content = """
val a : int -> int
(** A *)
val b : int -> int
(** B *)
val c : int -> int
(** C *)
"""
        assert docs(content) == {"a": "A", "b": "B", "c": "C"}

    def test_comment_before_and_after(self):
        content = "(** before *)\nval f : int -> int\n(** after *)\n\nval g : int -> int\n"

        assert docs(content) == {"f": "before\n\nafter", "g": ""}

    def test_ordinary_comments_are_not_documentation(self):
        content = """
(* an ordinary comment *)
val a : int -> int
(*** a banner ***)
val b : int -> int
(**)
val c : int -> int
(** *)
val d : int -> int
"""
        assert docs(content) == {"a": "", "b": "", "c": "", "d": ""}

    def test_ordinary_comment_does_not_bring_source_text_along(self):
        content = "(* see below *)\nval a : int -> int\nval b : int -> int\n(** B *)\n"

        assert docs(content) == {"a": "", "b": "B"}

    def test_blank_line_separates_a_comment_from_a_declaration(self):
        content = "val a : int -> int\n\n(** floating *)\n\nval b : int -> int\n"

        assert docs(content) == {"a": "", "b": ""}

    def test_multi_line_comment_loses_its_indentation(self):
        content = """
(** Resize an image.

    The aspect ratio is kept.
      - indented detail

    @param width in pixels *)
val resize : int -> int
"""
        assert docs(content)["resize"] == (
            "Resize an image.\n\nThe aspect ratio is kept.\n  - indented detail\n\n"
            "@param width in pixels"
        )

    def test_comment_with_code_and_nested_comment(self):
        content = 'val f : int -> int\n(** Returns [x + 1]; see (* note *) and "*)" . *)\n'

        assert docs(content)["f"] == 'Returns [x + 1]; see (* note *) and "*)" .'

    def test_declaration_spread_over_lines(self):
        content = "(** Doc *)\nval f :\n  int ->\n  int\n(** Other *)\n\nval g : int -> int\n"

        assert docs(content) == {"f": "Doc\n\nOther", "g": ""}

    def test_comment_after_an_attribute(self):
        content = 'val f : int -> int [@@deprecated "x"]\n(** Doc *)\n'

        assert docs(content) == {"f": "Doc"}

    def test_module_documentation(self):
        content = "(** The module.\n\n    More about it. *)\n\n(** A *)\nval a : int -> int\n"
        module = parse(content)

        assert module.doc == "The module.\n\nMore about it."
        assert module.functions[0].doc == "A"

    def test_first_comment_touching_a_declaration_is_not_module_documentation(self):
        module = parse("(** A *)\nval a : int -> int\n")

        assert module.doc == ""
        assert module.functions[0].doc == "A"

    def test_type_documentation(self):
        content = """
(** A user. *)
type user = { name : string; age : int }

type session
(** An open session. *)

type id = int  (** An identifier. *)

type shape = Circle | Square
"""
        module = parse(content)

        assert module.type_docs == {
            "user": "A user.",
            "session": "An open session.",
            "id": "An identifier.",
        }
        assert {t.name: t.doc for t in module.type_definitions} == {"user": "A user.", "shape": ""}

    def test_comments_on_fields_and_constructors_stay_inside_the_type(self):
        content = """
type user = {
  name : string;  (** the name *)
  age : int;  (** the age *)
}
val f : user -> int

type shape =
  | Circle  (** round *)
  | Square  (** not round *)
val g : shape -> int
"""
        module = parse(content)

        assert docs(content) == {"f": "", "g": ""}
        assert module.type_docs == {}

    def test_comment_below_a_variant_describes_the_type(self):
        module = parse("type shape =\n  | Circle\n  | Square  (** not round *)\n(** A shape. *)\n")

        assert module.type_docs == {"shape": "A shape."}

    def test_comments_inside_a_nested_module_stay_there(self):
        content = """
module M : sig
  (** inner *)
  val x : int -> int
  (** also inner *)
end
val g : int -> int
(** G *)
"""
        assert docs(content) == {"g": "G"}

    def test_comment_on_the_line_after_end_describes_what_follows(self):
        content = "module M : sig\n  val x : int -> int\nend\n(** G *)\nval g : int -> int\n"

        assert docs(content) == {"g": "G"}

    def test_documentation_of_a_skipped_declaration_is_dropped(self):
        content = "(** The version. *)\nval version : string\n\nval f : int -> int\n"

        assert docs(content) == {"f": ""}

    def test_last_declaration_of_a_repeated_value_keeps_its_own_documentation(self):
        content = "(** Old *)\nval f : int -> int\n\n(** New *)\nval f : string -> string\n"

        assert docs(content) == {"f": "New"}
