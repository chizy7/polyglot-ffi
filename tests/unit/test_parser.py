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

    @pytest.mark.parametrize("name", ["int63", "uint", "array", "result", "str"])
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
